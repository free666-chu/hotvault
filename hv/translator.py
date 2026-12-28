"""Offline multi-format translator for HotVault.

Translation is performed locally by Argos Translate / CTranslate2 machine
translation models under ``engines/argos`` (see ``hv.offline_mt``).  This
module never imports an LLM client and never calls DeepSeek or any remote AI
API.  Non-text files (images/audio/video) are copied to the translated folder
unchanged; text-bearing formats keep their original structure and layout.
"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import time
import zipfile
from pathlib import Path

from . import offline_mt, paths, store
from .extractor import EXT_KINDS, IMAGE_EXTS, TRANSLATABLE_EXTS

_PLAIN_TEXT_EXTS = {".txt"}
_MARKDOWN_EXTS = {".md", ".markdown"}
_SUBTITLE_EXTS = {".srt", ".vtt", ".ass", ".ssa", ".lrc"}
_LETTER_RE = re.compile(r"[A-Za-z\u00c0-\u024f\u0400-\u04ff\u3040-\u30ff\uac00-\ud7af]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


class TranslationError(RuntimeError):
    pass


def _lh_version() -> str:
    """Version string shown by the UI (kept under the old name for compatibility)."""
    try:
        return offline_mt._argos_version()
    except Exception:
        return "1.11.0"


def engine_info() -> dict:
    ok = offline_mt.is_available()
    return {
        "ok": ok,
        "version": _lh_version(),
        "models": offline_mt.translation_capabilities() if ok else [],
        "pairs": offline_mt.available_pairs() if ok else [],
        "engine": "Argos Translate（本地离线神经机器翻译，不调用大模型）",
    }


# Backwards-compatible no-ops (translation no longer needs any API key).
def sync_api_key(api_key: str = "", model: str = "") -> bool:
    return False


def remember_synced_key() -> str:
    return ""


def supported_for_translation(ext: str) -> bool:
    return (ext or "").lower() in TRANSLATABLE_EXTS


def is_already_simplified(text: str) -> bool:
    return offline_mt.is_simplified_chinese(text)


def target_language_code() -> str:
    return "zh"


# ---------------------------------------------------------------------------
#  low level text translation helpers
# ---------------------------------------------------------------------------

def _has_letters(text: str) -> bool:
    return bool(_LETTER_RE.search(text or ""))


def _translate_core(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return text
    if offline_mt.is_simplified_chinese(s):
        return text
    # Pure CJK (e.g. Traditional Chinese) never needs an MT model: OpenCC handles it.
    if not _LETTER_RE.search(s) and _CJK_RE.search(s):
        try:
            return offline_mt.translate(s, "zh")
        except Exception:
            return text
    if not _LETTER_RE.search(s):
        return text
    return offline_mt.translate(s)


def _tr_ws(text: str) -> str:
    """Translate text while preserving leading/trailing whitespace."""
    if not text or not text.strip():
        return text
    stripped = text.strip()
    if not _has_letters(stripped) and not _CJK_RE.search(stripped):
        return text
    if offline_mt.is_simplified_chinese(stripped):
        return text
    lead_len = len(text) - len(text.lstrip())
    lead, rest = text[:lead_len], text[lead_len:]
    trail_len = len(rest) - len(rest.rstrip())
    core, trail = (rest[: len(rest) - trail_len] if trail_len else rest), (rest[len(rest) - trail_len:] if trail_len else "")
    try:
        out = _translate_core(core)
    except offline_mt.MTError:
        raise
    except Exception:
        return text
    return lead + (out or core) + trail


def _read_text(path: Path) -> tuple[str, str]:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), enc
        except Exception:
            continue
    return data.decode("utf-8", errors="replace"), "utf-8"


def _write_text(path: Path, text: str, enc: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "w", encoding=enc if enc != "utf-8-sig" else "utf-8-sig", newline="") as f:
            f.write(text)
    except Exception:
        path.write_text(text, encoding="utf-8")


def _copy_file(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.resolve() == src.resolve():
        return dst
    shutil.copy2(src, dst)
    return dst


# ---------------------------------------------------------------------------
#  markdown / plain text
# ---------------------------------------------------------------------------

_MD_TOKEN_RE = re.compile(
    r"(`+[^`\n]*`+"
    r"|!\[[^\]\n]*\]\([^)\n]+\)"
    r"|\[[^\]\n]+\]\([^)\n]+\)"
    r"|https?://[^\s)\]>]+"
    r"|<[^>\n]+>"
    r"|\*\*|__|~~|\*|_)"
)


def _tr_md_inline_legacy(s: str) -> str:
    """逐小段翻译（占位符保护失败时的兜底，保证格式不丢失）。"""
    parts: list[str] = []
    pos = 0
    for m in _MD_TOKEN_RE.finditer(s):
        if m.start() > pos:
            parts.append(_tr_ws(s[pos:m.start()]))
        tok = m.group(0)
        if tok.startswith("![") or re.match(r"^\[[^\]]+\]\(", tok):
            mm = re.match(r"(!?)\[([^\]]*)\]\(([^)\n]+)\)", tok)
            if mm:
                bang, label, url = mm.groups()
                if label.strip():
                    label = _tr_ws(label)
                parts.append(f"{bang}[{label}]({url})")
            else:
                parts.append(tok)
        elif tok.startswith("`") or tok.startswith("http") or tok.startswith("<"):
            parts.append(tok)
        else:
            parts.append(tok)  # emphasis markers stay exactly as-is
        pos = m.end()
    if pos < len(s):
        parts.append(_tr_ws(s[pos:]))
    return "".join(parts)


def _tr_md_inline(s: str) -> str:
    """把整行（含强调标记/链接/代码）用 {Z0} 占位符保护后整句翻译，再原样还原格式。

    这样 Argos 不会把 "and" 之类的短片段孤立翻译成奇怪词句，同时 **加粗**、
    *斜体*、`代码`、[链接](url)、<u>下划线</u> 等标记与 URL 一个都不会丢。
    """
    protected: list[str] = []
    parts: list[str] = []
    prefix = "Z"
    while "{" + prefix in s:
        prefix = "Q" if prefix.startswith("Z") else prefix + "Q"
    tok_re = re.compile(r"\{" + re.escape(prefix) + r"(\d+)\}")
    def _ph(i: int) -> str:
        return "{" + prefix + str(i) + "}"
    pos = 0
    for m in _MD_TOKEN_RE.finditer(s):
        if m.start() > pos:
            parts.append(s[pos:m.start()])
        tok = m.group(0)
        val = None
        if tok.startswith("!["):
            mm = re.match(r"!\[([^\]]*)\]\(([^)\n]+)\)", tok)
            if mm:
                alt, url = mm.groups()
                alt_t = _tr_md_inline(alt) if alt.strip() else alt
                val = f"![{alt_t}]({url})"
        elif re.match(r"^\[[^\]]+\]\(", tok):
            mm = re.match(r"\[([^\]]+)\]\(([^)\n]+)\)", tok)
            if mm:
                label, url = mm.groups()
                label_t = _tr_md_inline(label) if label.strip() else label
                val = f"[{label_t}]({url})"
        else:
            # 行内代码、裸 URL、HTML 标签、强调标记：原样保护
            val = tok
        if val is None:
            parts.append(tok)
        else:
            idx = len(protected)
            protected.append(val)
            parts.append(_ph(idx))
        pos = m.end()
    if pos < len(s):
        parts.append(s[pos:])
    if not protected:
        return _tr_ws(s)
    template = "".join(parts)
    stripped_tpl = tok_re.sub("", template)
    if not _has_letters(stripped_tpl) and not _CJK_RE.search(stripped_tpl):
        # 整行只有图片/链接/标记（如单独的图片行），不把占位符丢给翻译器
        return tok_re.sub(lambda m: protected[int(m.group(1))], template)
    try:
        out = _tr_ws(template)
    except offline_mt.MTError:
        raise
    except Exception:
        return _tr_md_inline_legacy(s)
    found = tok_re.findall(out)
    if len(found) != len(protected) or set(map(int, found)) != set(range(len(protected))):
        return _tr_md_inline_legacy(s)
    # Argos 会在占位符两侧补空格；中文里紧贴标记更自然，去掉占位符外侧空白
    out = re.sub(r"[ \t]*\{" + re.escape(prefix) + r"\d+\}[ \t]*", lambda m: m.group(0).strip(), out)
    return tok_re.sub(lambda m: protected[int(m.group(1))], out)


_MD_HEADING_RE = re.compile(r"^(\s{0,3}#{1,6}\s+)(.*?)(\s+#+\s*)?$")
_MD_LIST_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])(\s+)(.*)$")
_MD_QUOTE_RE = re.compile(r"^(\s*(?:>\s?)+)(.*)$")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")


def _translate_markdown(raw: str) -> str:
    lines = raw.splitlines()
    out: list[str] = []
    in_fence = False
    fence = ""
    in_front = False
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if idx == 0 and stripped == "---":
            in_front = True
            out.append(line)
            continue
        if in_front:
            out.append(line)
            if stripped == "---":
                in_front = False
            continue
        if in_fence:
            out.append(line)
            if stripped.startswith(fence):
                in_fence = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = True
            fence = stripped[:3]
            out.append(line)
            continue
        if not stripped or stripped in ("---", "***", "___"):
            out.append(line)
            continue
        # link reference definitions: keep URL intact, translate optional title only
        if re.match(r"^\s*\[[^\]]+\]:\s*\S+", line):
            out.append(line)
            continue
        # pure HTML blocks are handled as inline (tags protected), keep if tag-only
        if _MD_TABLE_SEP_RE.match(line):
            out.append(line)
            continue
        if "|" in line and line.count("|") >= 2:
            pieces = line.split("|")
            for i, piece in enumerate(pieces):
                if piece.strip() and (_has_letters(piece) or _CJK_RE.search(piece)):
                    lead = piece[: len(piece) - len(piece.lstrip())]
                    trail = piece[len(piece.rstrip()):]
                    pieces[i] = lead + _tr_md_inline(piece.strip()) + trail
            out.append("|".join(pieces))
            continue
        m = _MD_HEADING_RE.match(line)
        if m:
            out.append(m.group(1) + _tr_md_inline(m.group(2)) + (m.group(3) or ""))
            continue
        m = _MD_QUOTE_RE.match(line)
        if m:
            out.append(m.group(1) + _tr_md_inline(m.group(2)))
            continue
        m = _MD_LIST_RE.match(line)
        if m:
            prefix, bullet, space, rest = m.groups()
            check = ""
            mc = re.match(r"^(\[[ xX]\]\s+)(.*)$", rest)
            if mc:
                check, rest = mc.groups()
            out.append(prefix + bullet + space + check + _tr_md_inline(rest))
            continue
        out.append(_tr_md_inline(line))
    return "\n".join(out) + ("\n" if raw.endswith("\n") else "")


def _translate_plain_text(raw: str) -> str:
    lines = raw.splitlines()
    out = [_tr_ws(ln) if ln.strip() else ln for ln in lines]
    return "\n".join(out) + ("\n" if raw.endswith("\n") else "")


# ---------------------------------------------------------------------------
#  HTML
# ---------------------------------------------------------------------------

_HTML_SKIP_TAGS = {"script", "style", "noscript", "code", "pre", "svg", "math", "kbd", "samp", "var", "textarea"}
_HTML_ATTRS = {"title", "alt", "placeholder", "aria-label"}


_HTML_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "body", "caption", "dd", "div", "dl", "dt",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
    "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot",
    "th", "thead", "tr", "ul", "title",
}
_HTML_BLOCK_CANDIDATES = {
    "address", "blockquote", "caption", "dd", "div", "dl", "dt", "figcaption", "h1", "h2", "h3",
    "h4", "h5", "h6", "li", "main", "p", "section", "td", "th", "title", "article",
}
_HTML_INNER_TOKEN_RE = re.compile(
    r"(<!--.*?-->"
    r"|<(code|pre|kbd|samp|var|script|style|svg|math|textarea)\b[^>]*>.*?</\2\s*>"
    r"|</?[A-Za-z][^>]*>)",
    re.I | re.S,
)


def _tr_html_inner(raw_inner: str) -> str | None:
    """Translate a block's inner HTML as one sentence while protecting every tag with {Z0} placeholders.

    Returns translated inner HTML; returns None when placeholders were lost/reordered so the
    caller can fall back to per-text-node translation without ever corrupting markup.
    """
    protected: list[str] = []
    parts: list[str] = []
    prefix = "Z"
    while "{" + prefix in raw_inner:
        prefix = "Q" if prefix.startswith("Z") else prefix + "Q"
    tok_re = re.compile(r"\{" + re.escape(prefix) + r"(\d+)\}")
    def _ph(i: int) -> str:
        return "{" + prefix + str(i) + "}"

    pos = 0
    for m in _HTML_INNER_TOKEN_RE.finditer(raw_inner):
        if m.start() > pos:
            parts.append(raw_inner[pos:m.start()])
        idx = len(protected)
        protected.append(m.group(0))
        parts.append(_ph(idx))
        pos = m.end()
    if pos < len(raw_inner):
        parts.append(raw_inner[pos:])
    if not protected:
        return _tr_ws(raw_inner) if _has_letters(raw_inner) or _CJK_RE.search(raw_inner) else raw_inner
    template = "".join(parts)
    stripped_tpl = tok_re.sub("", template)
    if not _has_letters(stripped_tpl) and not _CJK_RE.search(stripped_tpl):
        # 只有标签/图片/换行等没有可见文本，保留原样
        return raw_inner
    out = _tr_ws(template)
    found = tok_re.findall(out)
    if found != [str(i) for i in range(len(protected))]:
        return None
    out = re.sub(r"[ \t]*\{" + re.escape(prefix) + r"\d+\}[ \t]*", lambda m: m.group(0).strip(), out)
    return tok_re.sub(lambda m: protected[int(m.group(1))], out)


def _translate_html_text(raw: str) -> str:
    from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, Tag

    try:
        soup = BeautifulSoup(raw, "lxml")
    except Exception:
        soup = BeautifulSoup(raw, "html.parser")
    visible = soup.get_text(" ", strip=True)
    if offline_mt.is_simplified_chinese(visible):
        return raw

    def _skipped(node) -> bool:
        p = node.parent
        while p is not None and isinstance(p, Tag):
            if p.name and p.name.lower() in _HTML_SKIP_TAGS:
                return True
            if p.get("translate") == "no" or "notranslate" in (p.get("class") or []):
                return True
            p = p.parent
        return False

    # ---- pass 1: whole-block translation so inline tags don't cut sentences into fragments ----
    translated_ids: set[int] = set()
    for el in list(soup.find_all(_HTML_BLOCK_CANDIDATES)):
        if not isinstance(el, Tag):
            continue
        nm = (el.name or "").lower()
        if nm in _HTML_SKIP_TAGS or _skipped(el):
            continue
        # 只处理“叶子块”：内部没有其它块级标签，避免重复翻译整篇
        if any(isinstance(ch, Tag) and (ch.name or "").lower() in _HTML_BLOCK_TAGS for ch in el.find_all(True)):
            continue
        inner = el.decode_contents()
        if not inner.strip() or not el.get_text(" ", strip=True):
            continue
        try:
            translated = _tr_html_inner(inner)
        except offline_mt.MTError:
            raise
        except Exception:
            translated = None
        if translated is None or translated == inner:
            continue
        frag = BeautifulSoup(translated, "html.parser")
        el.clear()
        for child in list(frag.contents):
            el.append(child.extract())
        translated_ids.add(id(el))

    def _in_translated_block(node) -> bool:
        p = node.parent
        while p is not None and isinstance(p, Tag):
            if id(p) in translated_ids:
                return True
            p = p.parent
        return False

    # ---- pass 2: leftover standalone text nodes (rare; e.g. direct text in li with nested ul) ----
    for node in list(soup.descendants):
        if isinstance(node, (Comment, Doctype)):
            continue
        if isinstance(node, NavigableString):
            txt = str(node)
            if not txt.strip() or not _has_letters(txt):
                continue
            if _skipped(node) or _in_translated_block(node):
                continue
            try:
                new = _tr_ws(txt)
            except offline_mt.MTError:
                raise
            if new != txt:
                node.replace_with(new)

    for tag in list(soup.find_all(True)):
        if not isinstance(tag, Tag):
            continue
        if tag.name and tag.name.lower() in _HTML_SKIP_TAGS:
            continue
        for attr in _HTML_ATTRS:
            if attr in tag.attrs and isinstance(tag.attrs[attr], str):
                val = tag.attrs[attr]
                if val.strip() and _has_letters(val):
                    tag.attrs[attr] = _tr_ws(val)
        if tag.name == "meta" and tag.get("content"):
            key = (tag.get("name") or tag.get("property") or "").lower()
            if key in ("description", "og:title", "og:description", "twitter:title", "twitter:description") and _has_letters(str(tag.get("content"))):
                tag["content"] = _tr_ws(str(tag.get("content")))
        if tag.name == "html":
            tag["lang"] = "zh-CN"
        if tag.name == "meta" and (tag.get("charset") or ""):
            tag["charset"] = "utf-8"
        if tag.name == "meta" and str(tag.get("http-equiv", "")).lower() == "content-type":
            tag["content"] = "text/html; charset=utf-8"

    html = str(soup)
    if not html.lstrip().lower().startswith("<!doctype") and raw.lstrip().lower().startswith("<!doctype"):
        html = "<!doctype html>\n" + html
    return html


# ---------------------------------------------------------------------------
#  subtitles / lyrics
# ---------------------------------------------------------------------------

_MARKUP_RE = re.compile(r"(\{\\[^}]*\}|<[^>]+>|\\[Nnh]|\[[^\]]{1,20}\])")


def _tr_marked_line(line: str) -> str:
    parts = _MARKUP_RE.split(line)
    out: list[str] = []
    for p in parts:
        if not p:
            continue
        if _MARKUP_RE.fullmatch(p):
            out.append(p)
        elif _has_letters(p) or _CJK_RE.search(p):
            out.append(_tr_ws(p))
        else:
            out.append(p)
    return "".join(out)


def _translate_srt(raw: str) -> str:
    ending = "\r\n" if "\r\n" in raw else "\n"
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip("\r\n"))
    out_blocks: list[str] = []
    for block in blocks:
        lines = block.splitlines()
        res: list[str] = []
        for i, ln in enumerate(lines):
            if "-->" in ln or (i == 0 and ln.strip().isdigit()):
                res.append(ln)
            else:
                res.append(_tr_marked_line(ln))
        out_blocks.append("\n".join(res))
    return (ending * 2).join(out_blocks) + ending


def _translate_vtt(raw: str) -> str:
    lines = raw.splitlines()
    out: list[str] = []
    in_note = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("NOTE"):
            in_note = True
            out.append(ln)
            continue
        if in_note:
            out.append(ln)
            if not s:
                in_note = False
            continue
        if not s or "-->" in ln or s.startswith(("WEBVTT", "STYLE", "REGION", "Kind:", "Language:")) or s.isdigit():
            out.append(ln)
        else:
            out.append(_tr_marked_line(ln))
    return "\n".join(out) + ("\n" if raw.endswith("\n") else "")


def _translate_ass(raw: str) -> str:
    lines = raw.splitlines()
    out: list[str] = []
    section = ""
    fmt_fields: list[str] = []
    text_idx = -1
    for ln in lines:
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s.lower()
            fmt_fields, text_idx = [], -1
            out.append(ln)
            continue
        if section == "[events]":
            if s.lower().startswith("format:"):
                fmt_fields = [x.strip().lower() for x in s.split(":", 1)[1].split(",")]
                text_idx = fmt_fields.index("text") if "text" in fmt_fields else -1
                out.append(ln)
                continue
            if s.lower().startswith(("dialogue:", "comment:")) and text_idx >= 0:
                head, _, payload = ln.partition(":")
                fields = payload.split(",", len(fmt_fields) - 1) if fmt_fields else payload.split(",", 9)
                if 0 <= text_idx < len(fields):
                    fields[text_idx] = _tr_marked_line(fields[text_idx])
                    out.append(head + ":" + ",".join(fields))
                    continue
        out.append(ln)
    return "\n".join(out) + ("\n" if raw.endswith("\n") else "")


def _translate_lrc(raw: str) -> str:
    lines = raw.splitlines()
    out: list[str] = []
    ts_re = re.compile(r"^((?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\])+)(.*)$")
    for ln in lines:
        m = ts_re.match(ln)
        if m:
            out.append(m.group(1) + (_tr_marked_line(m.group(2)) if m.group(2).strip() else m.group(2)))
            continue
        mm = re.match(r"^\[(ti|al|au|by|re|ve|length|offset):(.*)\]$", ln.strip(), re.I)
        if mm:
            if mm.group(1).lower() in ("ti", "al") and _has_letters(mm.group(2)):
                out.append(f"[{mm.group(1)}:{_tr_ws(mm.group(2))}]")
            else:
                out.append(ln)
            continue
        out.append(_tr_marked_line(ln) if ln.strip() else ln)
    return "\n".join(out) + ("\n" if raw.endswith("\n") else "")


# ---------------------------------------------------------------------------
#  Office formats
# ---------------------------------------------------------------------------

def _translate_docx(src: Path, dst: Path) -> dict:
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(src))
    roots = [doc.element.body]
    try:
        for section in doc.sections:
            for part in (section.header, section.footer, section.first_page_header, section.first_page_footer,
                         section.even_page_header, section.even_page_footer):
                if part is not None and part._element is not None:
                    roots.append(part._element)
    except Exception:
        pass
    all_text = []
    for root in roots:
        for t in root.iter(qn("w:t")):
            if t.text:
                all_text.append(t.text)
    if offline_mt.is_simplified_chinese(" ".join(all_text)):
        _copy_file(src, dst)
        return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
    count = 0
    for root in roots:
        for t in root.iter(qn("w:t")):
            if t.text and (_has_letters(t.text) or offline_mt._CJK_RE.search(t.text)) and not offline_mt.is_simplified_chinese(t.text):
                try:
                    new = _tr_ws(t.text)
                except offline_mt.MTError:
                    raise
                if new != t.text:
                    t.text = new
                    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    count += 1
    doc.save(str(dst))
    return {"status": "translated", "note": f"已保留段落/表格/图片样式，翻译 {count} 个文本片段"}


def _translate_xlsx(src: Path, dst: Path) -> dict:
    import openpyxl

    wb = openpyxl.load_workbook(str(src), data_only=False)
    sample: list[str] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.strip():
                    sample.append(cell.value)
                    if len(sample) >= 300:
                        break
            if len(sample) >= 300:
                break
        if len(sample) >= 300:
            break
    if offline_mt.is_simplified_chinese(" ".join(sample[:200])):
        wb.close()
        _copy_file(src, dst)
        return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
    count = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if isinstance(v, str) and v.strip() and not v.lstrip().startswith("="):
                    if _has_letters(v) or _CJK_RE.search(v):
                        if offline_mt.is_simplified_chinese(v):
                            continue
                        new = _tr_ws(v)
                        if new != v:
                            cell.value = new
                            count += 1
    wb.save(str(dst))
    wb.close()
    return {"status": "translated", "note": f"已保留工作表/样式/公式，翻译 {count} 个单元格"}


def _translate_pptx(src: Path, dst: Path) -> dict:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(str(src))
    frames = []

    def collect(shapes):
        for sh in shapes:
            try:
                if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                    collect(sh.shapes)
                    continue
            except Exception:
                pass
            if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                frames.append(sh.text_frame)
            if getattr(sh, "has_table", False) and sh.has_table:
                for row in sh.table.rows:
                    for cell in row.cells:
                        frames.append(cell.text_frame)

    for slide in prs.slides:
        collect(slide.shapes)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            frames.append(slide.notes_slide.notes_text_frame)

    sample = " ".join(r.text for tf in frames for p in tf.paragraphs for r in p.runs if r.text)
    if offline_mt.is_simplified_chinese(sample):
        _copy_file(src, dst)
        return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
    count = 0
    for tf in frames:
        for p in tf.paragraphs:
            for r in p.runs:
                if r.text and (_has_letters(r.text) or _CJK_RE.search(r.text)) and not offline_mt.is_simplified_chinese(r.text):
                    txt = r.text
                    # keep trailing line break/whitespace semantics
                    new = _tr_ws(txt)
                    if new != txt:
                        r.text = new
                        count += 1
    prs.save(str(dst))
    return {"status": "translated", "note": f"已保留幻灯片/文本框/表格/备注样式，翻译 {count} 个文本片段"}


def _translate_pdf(src: Path, dst: Path, log=None) -> dict:
    try:
        try:
            import pymupdf as fitz  # newer PyMuPDF
        except Exception:
            import fitz  # type: ignore
    except Exception as e:  # noqa: BLE001
        raise TranslationError(f"缺少 PyMuPDF，无法翻译 PDF: {e}") from e

    doc = fitz.open(str(src))
    if doc.needs_pass:
        doc.close()
        raise TranslationError("PDF 已加密，无法翻译")
    pages_data = []
    total_chars = 0
    sample_parts = []
    for page in doc:
        d = page.get_text("dict")
        blocks = []
        for b in d.get("blocks", []):
            if b.get("type") != 0:
                continue
            lines = b.get("lines", [])
            text = "\n".join("".join(s.get("text", "") for s in ln.get("spans", [])) for ln in lines).strip()
            if not text:
                continue
            sizes = [s.get("size", 10.0) for ln in lines for s in ln.get("spans", [])]
            colors = [s.get("color", 0) for ln in lines for s in ln.get("spans", [])]
            color = max(set(colors), key=colors.count) if colors else 0
            fs = sum(sizes) / len(sizes) if sizes else 10.0
            blocks.append({"rect": b["bbox"], "text": text, "fontsize": fs, "color": color})
            total_chars += len(text)
            if len(sample_parts) < 200:
                sample_parts.append(text)
        pages_data.append((page, blocks))
    if total_chars < 20:
        doc.close()
        _copy_file(src, dst)
        return {"status": "copied", "note": "PDF 无可提取文本层（可能是扫描件），已原样复制"}
    if offline_mt.is_simplified_chinese(" ".join(sample_parts)):
        doc.close()
        _copy_file(src, dst)
        return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}

    translated_pages = 0
    failed_blocks = 0
    for page, blocks in pages_data:
        if not blocks:
            continue
        prepared = []
        for b in blocks:
            rect = fitz.Rect(b["rect"])
            translated = _translate_core(b["text"])
            if not translated or translated == b["text"]:
                continue
            translated = translated.replace("\n", " ")
            prepared.append((rect, translated, b["fontsize"], b["color"]))
            try:
                page.add_redact_annot(rect, fill=False)
            except Exception:
                page.add_redact_annot(rect)
        if not prepared:
            continue
        try:
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)
        except Exception:
            try:
                page.apply_redactions()
            except Exception:
                pass
        for rect, translated, fs, color in prepared:
            color_arg = (0, 0, 0)
            try:
                r, g, b = fitz.utils.sRGB_to_rgb(color) if hasattr(fitz, "utils") else ((color >> 16) & 255, (color >> 8) & 255, color & 255)
                color_arg = (r / 255.0, g / 255.0, b / 255.0)
            except Exception:
                pass
            size = max(4.0, min(float(fs or 10.0), 48.0))
            placed = False
            while size >= 3.5:
                try:
                    rc = page.insert_textbox(rect, translated, fontsize=size, fontname="china-s",
                                             color=color_arg, lineheight=1.12, align=0)
                except Exception:
                    rc = -1
                if rc is not None and rc >= 0:
                    placed = True
                    break
                size -= max(0.4, size * 0.08)
            if not placed:
                failed_blocks += 1
                try:
                    page.insert_textbox(rect, translated, fontsize=3.5, fontname="china-s",
                                        color=color_arg, lineheight=1.05, align=0)
                except Exception:
                    pass
        translated_pages += 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.save(str(dst), garbage=3, deflate=True)
    except Exception:
        doc.save(str(dst))
    doc.close()
    note = f"已保留页面尺寸/图片/矢量布局，翻译 {translated_pages} 页"
    if failed_blocks:
        note += f"（{failed_blocks} 个文本块字号已自动缩小）"
    return {"status": "translated", "note": note}


# ---------------------------------------------------------------------------
#  CSV / JSON / EPUB / ODT
# ---------------------------------------------------------------------------

def _translate_csv(src: Path, dst: Path, delimiter: str | None = None) -> dict:
    raw, enc = _read_text(src)
    sample = raw[:20000]
    if offline_mt.is_simplified_chinese(sample):
        _copy_file(src, dst)
        return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
    delim = delimiter or ("\t" if src.suffix.lower() == ".tsv" else ",")
    try:
        rows = list(csv.reader(io.StringIO(raw), delimiter=delim))
    except Exception:
        return _translate_plain_file(src, dst)
    for row in rows:
        for i, cell in enumerate(row):
            if cell.strip() and (_has_letters(cell) or _CJK_RE.search(cell)):
                if re.match(r"^https?://\S+$", cell.strip()) or "@" in cell and " " not in cell:
                    continue
                if offline_mt.is_simplified_chinese(cell):
                    continue
                row[i] = _tr_ws(cell)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delim, lineterminator="\r\n" if "\r\n" in raw else "\n")
    w.writerows(rows)
    _write_text(dst, buf.getvalue(), enc)
    return {"status": "translated", "note": "已保留行列结构与分隔符，单元格已译为简体中文"}


def _translate_json_file(src: Path, dst: Path) -> dict:
    raw, enc = _read_text(src)
    try:
        data = json.loads(raw)
    except Exception:
        return _translate_plain_file(src, dst)
    sample = json.dumps(data, ensure_ascii=False)[:20000]
    if offline_mt.is_simplified_chinese(sample):
        _copy_file(src, dst)
        return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}

    def walk(x):
        if isinstance(x, str):
            if x.strip() and not re.match(r"^https?://\S+$", x.strip()) and (_has_letters(x) or _CJK_RE.search(x)):
                if offline_mt.is_simplified_chinese(x):
                    return x
                return _tr_ws(x)
            return x
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    out = walk(data)
    _write_text(dst, json.dumps(out, ensure_ascii=False, indent=2), enc)
    return {"status": "translated", "note": "已保留 JSON 键名与层级结构，字符串值已译为简体中文"}


def _translate_plain_file(src: Path, dst: Path) -> dict:
    raw, enc = _read_text(src)
    if offline_mt.is_simplified_chinese(raw):
        _copy_file(src, dst)
        return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
    _write_text(dst, _translate_plain_text(raw), enc)
    return {"status": "translated", "note": "已按行保留纯文本结构"}


def _translate_epub(src: Path, dst: Path) -> dict:
    with zipfile.ZipFile(src, "r") as zin:
        names = zin.namelist()
        if not names:
            _copy_file(src, dst)
            return {"status": "copied", "note": "EPUB 为空，已原样复制"}
        sample = []
        for n in names:
            if n.lower().endswith((".xhtml", ".html", ".htm", ".opf", ".ncx")):
                try:
                    sample.append(zin.read(n).decode("utf-8", errors="replace")[:12000])
                except Exception:
                    pass
        if offline_mt.is_simplified_chinese(re.sub(r"<[^>]+>", " ", " ".join(sample))):
            _copy_file(src, dst)
            return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dst, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                name = info.filename.lower()
                if name.endswith((".xhtml", ".html", ".htm")):
                    try:
                        text = data.decode("utf-8")
                        new = _translate_html_text(text)
                        data = new.encode("utf-8")
                    except Exception:
                        pass
                elif name.endswith(".opf") or name.endswith(".ncx"):
                    try:
                        text = data.decode("utf-8")
                        # translate XML text content and common attributes while keeping tags
                        parts = re.split(r"(<[^>]+>)", text)
                        out = []
                        for p in parts:
                            if p.startswith("<") or not p.strip():
                                out.append(p)
                            elif _has_letters(p):
                                out.append(_tr_ws(p))
                            else:
                                out.append(p)
                        data = "".join(out).encode("utf-8")
                    except Exception:
                        pass
                zout.writestr(info, data)
    return {"status": "translated", "note": "已保留 EPUB 章节/目录/样式结构，正文已译为简体中文"}


def _translate_odt(src: Path, dst: Path) -> dict:
    with zipfile.ZipFile(src, "r") as zin:
        try:
            content = zin.read("content.xml").decode("utf-8", errors="replace")
        except Exception:
            _copy_file(src, dst)
            return {"status": "copied", "note": "ODT 缺少 content.xml，已原样复制"}
        plain = re.sub(r"<[^>]+>", " ", content)
        if offline_mt.is_simplified_chinese(plain):
            _copy_file(src, dst)
            return {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
        parts = re.split(r"(<[^>]+>)", content)
        out = []
        for p in parts:
            if p.startswith("<") or not p.strip():
                out.append(p)
            elif _has_letters(p) or _CJK_RE.search(p):
                out.append(_tr_ws(p))
            else:
                out.append(p)
        new_content = "".join(out).encode("utf-8")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dst, "w") as zout:
            for info in zin.infolist():
                data = new_content if info.filename == "content.xml" else zin.read(info.filename)
                zout.writestr(info, data)
    return {"status": "translated", "note": "已保留 ODT 文档结构与样式，正文已译为简体中文"}


# ---------------------------------------------------------------------------
#  public entry points
# ---------------------------------------------------------------------------

def translate_file(src: str | Path, dst_dir: str | Path, dst_name: str | None = None, log=None,
                   model: str | None = None, dst_lang: str | None = None) -> dict:
    """Translate one file offline into Simplified Chinese, preserving format/layout."""
    src = Path(src)
    dst_dir = Path(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / (dst_name or src.name)
    ext = src.suffix.lower()
    t0 = time.time()

    if not src.exists():
        return {"ok": False, "status": "failed", "src": src.name, "dst": dst.name, "error": "文件不存在", "elapsed": 0}

    if ext not in TRANSLATABLE_EXTS:
        try:
            _copy_file(src, dst)
            kind = EXT_KINDS.get(ext, "文件")
            note = f"{kind}无文本可翻译，已原样复制到翻译版"
            if ext in (".doc", ".xls", ".ppt"):
                note = "旧版二进制 Office 格式无法无损改写，已原样复制（建议下载 .docx/.xlsx/.pptx 版本）"
            return {"ok": True, "status": "copied", "src": src.name, "dst": dst.name,
                    "note": note, "elapsed": round(time.time() - t0, 2)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "status": "failed", "src": src.name, "dst": dst.name,
                    "error": str(e), "elapsed": round(time.time() - t0, 2)}

    try:
        settings = store.load_settings()
        max_mb = float(settings["translate"].get("max_file_mb", 40) or 40)
        if src.stat().st_size > max_mb * 1024 * 1024:
            _copy_file(src, dst)
            return {"ok": True, "status": "copied", "src": src.name, "dst": dst.name,
                    "note": f"文件超过 {max_mb:g}MB 翻译上限，已原样复制", "elapsed": round(time.time() - t0, 2)}

        if not offline_mt.is_available():
            raise TranslationError("离线翻译器 Argos 模型未就绪，请运行 scripts\\install_argos_models.py 安装语言包")

        info: dict
        if ext in _PLAIN_TEXT_EXTS:
            info = _translate_plain_file(src, dst)
        elif ext in _MARKDOWN_EXTS:
            raw, enc = _read_text(src)
            if offline_mt.is_simplified_chinese(raw):
                _copy_file(src, dst)
                info = {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
            else:
                _write_text(dst, _translate_markdown(raw), enc)
                info = {"status": "translated", "note": "已保留 Markdown 标题/列表/代码块/链接结构"}
        elif ext in (".html", ".htm"):
            raw, enc = _read_text(src)
            out = _translate_html_text(raw)
            if out == raw:
                _copy_file(src, dst)
                info = {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
            else:
                _write_text(dst, out, "utf-8")
                info = {"status": "translated", "note": "已保留 HTML 标签/样式/链接结构，可见文本译为简体中文"}
        elif ext == ".srt":
            raw, enc = _read_text(src)
            if offline_mt.is_simplified_chinese(raw):
                _copy_file(src, dst)
                info = {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
            else:
                _write_text(dst, _translate_srt(raw), enc)
                info = {"status": "translated", "note": "已保留字幕序号与时间轴"}
        elif ext == ".vtt":
            raw, enc = _read_text(src)
            if offline_mt.is_simplified_chinese(raw):
                _copy_file(src, dst)
                info = {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
            else:
                _write_text(dst, _translate_vtt(raw), enc)
                info = {"status": "translated", "note": "已保留 WebVTT 时间轴与块结构"}
        elif ext in (".ass", ".ssa"):
            raw, enc = _read_text(src)
            if offline_mt.is_simplified_chinese(raw):
                _copy_file(src, dst)
                info = {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
            else:
                _write_text(dst, _translate_ass(raw), enc)
                info = {"status": "translated", "note": "已保留 ASS/SSA 样式表与时间轴"}
        elif ext == ".lrc":
            raw, enc = _read_text(src)
            if offline_mt.is_simplified_chinese(raw):
                _copy_file(src, dst)
                info = {"status": "copied", "note": "原文已是简体中文，无需翻译，保持原格式"}
            else:
                _write_text(dst, _translate_lrc(raw), enc)
                info = {"status": "translated", "note": "已保留 LRC 时间标签与元数据"}
        elif ext == ".docx":
            info = _translate_docx(src, dst)
        elif ext == ".xlsx":
            info = _translate_xlsx(src, dst)
        elif ext == ".pptx":
            info = _translate_pptx(src, dst)
        elif ext == ".pdf":
            info = _translate_pdf(src, dst, log=log)
        elif ext in (".csv", ".tsv"):
            info = _translate_csv(src, dst, delimiter="\t" if ext == ".tsv" else ",")
        elif ext == ".json":
            info = _translate_json_file(src, dst)
        elif ext == ".epub":
            info = _translate_epub(src, dst)
        elif ext == ".odt":
            info = _translate_odt(src, dst)
        else:
            _copy_file(src, dst)
            info = {"status": "copied", "note": "暂不支持该格式直接翻译，已原样复制"}

        return {"ok": True, "status": info.get("status", "translated"), "src": src.name, "dst": dst.name,
                "note": info.get("note", ""), "elapsed": round(time.time() - t0, 2), "engine": "argos-offline"}
    except Exception as e:  # noqa: BLE001
        err = str(e)
        if log:
            try:
                log(f"翻译失败 [{src.name}]: {err[:200]}")
            except Exception:
                pass
        return {"ok": False, "status": "failed", "src": src.name, "dst": dst.name,
                "error": err[:300], "elapsed": round(time.time() - t0, 2)}


def translate_long_text(text: str, log=None, chunk_size: int = 3200) -> str:
    """Translate long plain text offline, keeping blank-line / line structure."""
    text = text or ""
    if not text.strip():
        return ""
    return _translate_plain_text(text)


def test_engine() -> dict:
    """Run a tiny end-to-end translation through the local Argos engine."""
    t0 = time.time()
    try:
        if not offline_mt.is_available():
            return {"ok": False, "error": "离线翻译模型未安装（engines/argos/packages 为空）"}
        src, out = offline_mt.test_translation()
        if not out or out.strip() == src.strip():
            return {"ok": False, "error": "离线翻译器未返回译文"}
        return {"ok": True, "reply": out, "source": src, "elapsed": round(time.time() - t0, 2),
                "status": "translated", "version": _lh_version(), "models": engine_info()["models"]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}