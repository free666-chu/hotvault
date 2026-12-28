# -*- coding: utf-8 -*-
"""把抓取到的正文 HTML 导出为 Word (.docx)。

目标：不只把文字塞进 Word，而是尽量还原原页面场景——
标题层级、正文字体/字号/颜色、对齐、行距、首行缩进、加粗/斜体/下划线/删除线、
超链接、项目符号/编号列表、引用块（浅底色 + 左边线）、代码块、表格（含表头底色与合并单元格）、
正文内嵌图片（按原比例缩放并居中，带图注）、分隔线、页眉页脚与页码。
不调用大模型，纯本地 python-docx 生成。
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, NavigableString, Tag
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from PIL import Image as PILImage

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

SKIP_TAGS = {
    "script", "style", "noscript", "template", "iframe", "svg", "canvas",
    "form", "input", "button", "select", "textarea", "object", "embed", "nav", "footer",
    "meta", "link", "head",
}

BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "header", "footer", "aside", "address", "center",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "ul", "ol", "li",
    "table", "figure", "figcaption", "hr", "dl", "dt", "dd", "details", "summary",
}

INLINE_SEMANTIC = {
    "strong", "b", "em", "i", "u", "ins", "s", "strike", "del", "mark", "code", "kbd", "samp",
    "sup", "sub", "small", "span", "a", "abbr", "time", "cite", "q", "label", "font", "bdi", "bdo",
    "var", "wbr",
}

NAMED_COLORS = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000", "blue": "#0000ff",
    "gray": "#808080", "grey": "#808080", "silver": "#c0c0c0", "maroon": "#800000", "navy": "#000080",
    "olive": "#808000", "purple": "#800080", "teal": "#008080", "yellow": "#ffff00", "orange": "#ffa500",
    "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3",
    "whitesmoke": "#f5f5f5", "gainsboro": "#dcdcdc", "beige": "#f5f5dc", "ivory": "#fffff0",
    "transparent": "transparent",
}

DEFAULT_FONT = "Georgia"
DEFAULT_FONT_EA = "微软雅黑"
MONO_FONT = "Consolas"
DEFAULT_TEXT = (31, 35, 40)
DEFAULT_ACCENT = "#1f4e79"
DEFAULT_LINK = "#1a56c4"


# ---------------------------------------------------------------------------
# 颜色与 CSS 工具
# ---------------------------------------------------------------------------

def _parse_color(value: str) -> tuple[int, int, int] | None:
    v = (value or "").strip().lower()
    if not v or v in ("transparent", "inherit", "initial", "unset", "none", "currentcolor"):
        return None
    v = NAMED_COLORS.get(v, v)
    if v == "transparent":
        return None
    m = re.match(r"^#([0-9a-f]{3,8})$", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h[:3])
        if len(h) >= 6:
            try:
                return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            except Exception:
                return None
    m = re.match(r"^rgba?\(\s*([\d.]+%?)\s*[, ]\s*([\d.]+%?)\s*[, ]\s*([\d.]+%?)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$", v)
    if m:
        try:
            alpha = 1.0
            if m.group(4) is not None:
                a = m.group(4)
                alpha = float(a[:-1]) / 100 if a.endswith("%") else float(a)
            if alpha <= 0.06:
                return None
            vals = []
            for g in (m.group(1), m.group(2), m.group(3)):
                if g.endswith("%"):
                    vals.append(int(float(g[:-1]) * 2.55))
                else:
                    vals.append(int(float(g)))
            return tuple(max(0, min(255, x)) for x in vals)
        except Exception:
            return None
    m = re.match(r"^hsla?\(([^)]+)\)$", v)
    if m:
        try:
            import colorsys
            parts = [p.strip() for p in re.split(r"[, ]+", m.group(1)) if p.strip()]
            h = float(parts[0].replace("deg", "")) % 360 / 360.0
            s = float(parts[1].rstrip("%")) / 100.0
            l = float(parts[2].rstrip("%")) / 100.0
            r, g, b = colorsys.hls_to_rgb(h, l, s)
            return int(r * 255), int(g * 255), int(b * 255)
        except Exception:
            return None
    return None


def _hex_color(rgb: tuple[int, int, int] | None, default: str = "") -> str:
    if not rgb:
        return default
    return "%02x%02x%02x" % rgb


def _luminance(rgb: tuple[int, int, int] | None) -> float:
    if not rgb:
        return 0.0
    r, g, b = rgb
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


def _is_dark(rgb: tuple[int, int, int] | None) -> bool:
    return rgb is not None and _luminance(rgb) < 0.55


def _is_light(rgb: tuple[int, int, int] | None) -> bool:
    return rgb is not None and _luminance(rgb) > 0.84


def _parse_length_pt(value: str, base_pt: float = 11.0, root_pt: float = 11.0) -> float | None:
    v = (value or "").strip().lower()
    if not v or v in ("auto", "none", "normal", "inherit", "initial"):
        return None
    m = re.match(r"^(-?[\d.]+)\s*(px|pt|em|rem|%|cm|mm|in|pc)?$", v)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or "px"
    if unit == "px":
        return num * 0.75
    if unit == "pt":
        return num
    if unit == "em":
        return num * base_pt
    if unit == "rem":
        return num * root_pt
    if unit == "%":
        return num / 100.0 * base_pt
    if unit == "cm":
        return num * 28.3465
    if unit == "mm":
        return num * 2.83465
    if unit == "in":
        return num * 72.0
    if unit == "pc":
        return num * 12.0
    return None


def _parse_line_height(value: str, font_pt: float) -> float | None:
    v = (value or "").strip().lower()
    if not v or v == "normal":
        return None
    try:
        if re.match(r"^[\d.]+$", v):
            n = float(v)
            return max(1.0, min(3.2, n))
    except Exception:
        pass
    pt = _parse_length_pt(v, base_pt=font_pt)
    if pt and font_pt > 0:
        return max(1.0, min(3.2, pt / font_pt))
    return None


def _parse_declarations(text: str, css_vars: dict[str, str] | None = None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not text:
        return out
    # 去掉注释；按分号切分（忽略括号里的分号）
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    buf, depth = [], 0
    parts = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        if ch == ";" and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    for part in parts:
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        v = v.strip()
        if not k:
            continue
        v = re.sub(r"\s*!important\s*$", "", v, flags=re.I).strip()
        if css_vars and "var(" in v:
            def _sub(m):
                name = m.group(1).strip()
                return css_vars.get(name, m.group(0))
            v = re.sub(r"var\(\s*(--[\w-]+)\s*(?:,[^)]*)?\)", _sub, v)
        if "var(" in v:
            continue
        out[k] = v
    return out


def _parse_simple_selector(token: str) -> dict | None:
    token = token.strip()
    if not token or token == "*":
        return {"tag": None, "id": None, "classes": []}
    if not re.match(r"^[A-Za-z][\w-]*(?:[.#][\w-]+)*$|^[.#][\w-]+(?:[.#][\w-]+)*$", token):
        return None
    tag = None
    id_ = None
    classes: list[str] = []
    rest = token
    m = re.match(r"^([A-Za-z][\w-]*)", rest)
    if m:
        tag = m.group(1).lower()
        rest = rest[m.end():]
    for mm in re.finditer(r"([.#])([\w-]+)", rest):
        if mm.group(1) == ".":
            classes.append(mm.group(2))
        else:
            id_ = mm.group(2)
    return {"tag": tag, "id": id_, "classes": classes}


def _parse_css(*css_texts: str) -> tuple[list[dict], dict[str, str]]:
    rules: list[dict] = []
    css_vars: dict[str, str] = {}
    order = 0
    for css in css_texts:
        if not css:
            continue
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            sel_raw = m.group(1).strip()
            decl_raw = m.group(2).strip()
            if not sel_raw or sel_raw.startswith("@"):
                continue
            decls = _parse_declarations(decl_raw, css_vars)
            for sel in sel_raw.split(","):
                sel = sel.strip()
                if not sel:
                    continue
                if sel in (":root", "html"):
                    for k, v in decls.items():
                        if k.startswith("--"):
                            css_vars[k] = v
                    continue
                if ":" in sel or "[" in sel or ">" in sel or "+" in sel or "~" in sel or "*" in sel:
                    continue
                tokens = sel.split()
                parsed = []
                ok = True
                for tok in tokens:
                    ps = _parse_simple_selector(tok)
                    if not ps:
                        ok = False
                        break
                    parsed.append(ps)
                if not ok or not parsed:
                    continue
                spec = 0
                for ps in parsed:
                    spec += (100 if ps["id"] else 0) + 10 * len(ps["classes"]) + (1 if ps["tag"] else 0)
                order += 1
                rules.append({"spec": spec, "order": order, "tokens": parsed, "decls": decls})
    return rules, css_vars


def _match_simple(node: Tag, simple: dict) -> bool:
    if simple.get("tag") and node.name.lower() != simple["tag"]:
        return False
    if simple.get("id") and node.get("id") != simple["id"]:
        return False
    cls = set(node.get("class") or [])
    for c in simple.get("classes") or []:
        if c not in cls:
            return False
    return True


def _match_selector(node: Tag, tokens: list[dict]) -> bool:
    if not _match_simple(node, tokens[-1]):
        return False
    if len(tokens) == 1:
        return True
    anc = node.parent
    idx = len(tokens) - 2
    while anc is not None and isinstance(anc, Tag) and idx >= 0:
        if _match_simple(anc, tokens[idx]):
            idx -= 1
        anc = anc.parent
    return idx < 0


def _camel(text: str) -> str:
    return text or ""


# ---------------------------------------------------------------------------
# DocxBuilder
# ---------------------------------------------------------------------------

class DocxBuilder:
    def __init__(self, *, title: str, source_name: str = "", source_url: str = "", published_at: str = "",
                 fetched_at: str = "", author: str = "", site_label: str = "", image_map: dict[str, Path] | None = None,
                 gallery_paths: list[Path] | None = None, extra_css: str = "", translated: bool = False,
                 cache_dir: Path | None = None, referer: str = ""):
        self.title = (title or "").strip()
        self.source_name = source_name or ""
        self.source_url = source_url or ""
        self.published_at = published_at or ""
        self.fetched_at = fetched_at or ""
        self.author = author or ""
        self.site_label = site_label or ""
        self.image_map = image_map or {}
        self.gallery_paths = gallery_paths or []
        self.translated = translated
        self.cache_dir = cache_dir
        self.referer = referer or source_url
        self.stats = {"paragraphs": 0, "images": 0, "tables": 0, "links": 0, "image_failed": 0}

        self.doc = Document()
        self._setup_page_and_styles()
        self.css_rules: list[dict] = []
        self.css_vars: dict[str, str] = {}
        self.base_style: dict[str, Any] = {}
        self.accent = DEFAULT_ACCENT
        self._init_css(extra_css)
        self._setup_header_footer()

    # ---------------- page / style ----------------

    def _setup_page_and_styles(self):
        doc = self.doc
        sec = doc.sections[0]
        sec.orientation = WD_ORIENT.PORTRAIT
        sec.page_width = Cm(21.0)
        sec.page_height = Cm(29.7)
        sec.top_margin = Cm(2.1)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(2.2)
        sec.right_margin = Cm(2.2)
        sec.header_distance = Cm(1.0)
        sec.footer_distance = Cm(1.0)
        try:
            st = doc.styles["Normal"]
            st.font.name = DEFAULT_FONT
            st.font.size = Pt(11)
            st.paragraph_format.space_after = Pt(0)
            st.paragraph_format.line_spacing = 1.15
            rpr = st.element.get_or_add_rPr()
            rfonts = rpr.find(qn("w:rFonts"))
            if rfonts is None:
                rfonts = OxmlElement("w:rFonts")
                rpr.append(rfonts)
            rfonts.set(qn("w:eastAsia"), DEFAULT_FONT_EA)
            rfonts.set(qn("w:ascii"), DEFAULT_FONT)
            rfonts.set(qn("w:hAnsi"), DEFAULT_FONT)
        except Exception:
            pass

    def _init_css(self, extra_css: str):
        # CSS 来自正文 HTML 的 <style> 和原网页的 <style>；无样式时使用内置干净排版
        self.css_rules, self.css_vars = _parse_css(extra_css)

    def set_body_css(self, soup: BeautifulSoup, extra_css: str = ""):
        """根据原页面 body 的 CSS 确定默认字体/字号/颜色（仅取安全值）。"""
        if extra_css:
            rules, css_vars = _parse_css(extra_css)
            if rules:
                self.css_rules = rules
            self.css_vars.update(css_vars)
        base = self._default_style()
        body = soup.body if isinstance(soup, BeautifulSoup) else None
        if isinstance(body, Tag):
            base = self._compute_style(body, base)
        # 清理 body 背景（Word 页面保持白纸）；保留深色文字/字体/字号/行距
        base["background"] = None
        base["border_left"] = None
        base["indent_left_cm"] = 0.0
        if not base.get("color"):
            base["color"] = DEFAULT_TEXT
        self.base_style = base
        # 从 CSS 中找主题色（链接色/标题色）
        acc = None
        for r in sorted(self.css_rules, key=lambda x: (x["spec"], x["order"])):
            d = r["decls"]
            if not acc and ("color" in d) and any(t.get("tag") == "a" for t in r["tokens"]):
                c = _parse_color(d["color"])
                if c and not _is_light(c) and not _is_light(c) and max(c) - min(c) > 25:
                    acc = "#%02x%02x%02x" % c
        self.accent = acc or DEFAULT_ACCENT

    def _default_style(self) -> dict[str, Any]:
        return {
            "font_family": DEFAULT_FONT,
            "font_ea": DEFAULT_FONT_EA,
            "font_pt": 11.0,
            "bold": False,
            "italic": False,
            "underline": False,
            "strike": False,
            "sup": False,
            "sub": False,
            "color": DEFAULT_TEXT,
            "background": None,
            "align": None,
            "line_height": None,
            "text_indent_pt": None,
            "border_left": None,   # (pt, "#rrggbb")
            "indent_left_cm": 0.0,
            "indent_right_cm": 0.0,
            "mono": False,
        }

    def _compute_style(self, node: Tag, parent: dict[str, Any]) -> dict[str, Any]:
        st = dict(parent)
        # 继承的字段保留自 parent；节点自身 CSS 覆盖
        st.setdefault("font_family", DEFAULT_FONT)
        st.setdefault("font_ea", DEFAULT_FONT_EA)
        st.setdefault("font_pt", 11.0)
        st.setdefault("color", DEFAULT_TEXT)
        st.setdefault("background", None)
        st.setdefault("border_left", None)
        st.setdefault("indent_left_cm", 0.0)
        st.setdefault("indent_right_cm", 0.0)
        st.setdefault("text_indent_pt", None)

        decls: list[tuple[int, int, dict]] = []
        for r in self.css_rules:
            try:
                if _match_selector(node, r["tokens"]):
                    decls.append((r["spec"], r["order"], r["decls"]))
            except Exception:
                continue
        decls.sort(key=lambda x: (x[0], x[1]))
        merged: dict[str, str] = {}
        for _, _, d in decls:
            merged.update(d)
        inline = node.get("style") if isinstance(node, Tag) else None
        if inline:
            merged.update(_parse_declarations(str(inline), self.css_vars))
        if not merged:
            return st

        # font-family
        fam = merged.get("font-family")
        if fam:
            first = fam.split(",")[0].strip().strip("'\"").lower()
            mono_hint = any(x in first for x in ("mono", "consolas", "courier", "menlo", "code"))
            if mono_hint:
                st["font_family"] = MONO_FONT
                st["font_ea"] = MONO_FONT
                st["mono"] = True
            elif first and first not in ("inherit", "initial", "revert"):
                clean_fam = fam.split(",")[0].strip().strip("'\"")
                st["font_family"] = clean_fam[:60] or st.get("font_family", DEFAULT_FONT)
                if not st.get("_ea_set"):
                    st["font_ea"] = DEFAULT_FONT_EA

        # font-size
        if "font-size" in merged:
            fs = _parse_length_pt(merged["font-size"], base_pt=float(parent.get("font_pt", 11.0)), root_pt=11.0)
            if fs:
                st["font_pt"] = max(7.0, min(46.0, fs))

        if "font-weight" in merged:
            w = merged["font-weight"].strip().lower()
            if w in ("bold", "bolder"):
                st["bold"] = True
            elif w in ("normal", "lighter"):
                st["bold"] = False
            elif w.isdigit():
                st["bold"] = int(w) >= 600
        if "font-style" in merged:
            st["italic"] = merged["font-style"].strip().lower() in ("italic", "oblique")

        if "color" in merged:
            c = _parse_color(merged["color"])
            if c is not None and not _is_light(c):
                st["color"] = c

        bg_val = merged.get("background-color") or merged.get("background")
        if bg_val:
            # background 可能是简写：只取其中颜色
            c = None
            for tok in str(bg_val).split():
                c = _parse_color(tok)
                if c is not None:
                    break
            if c is None:
                c = _parse_color(str(bg_val).strip())
            if c is not None and not _is_light(c):
                st["background"] = c

        if "text-align" in merged:
            al = merged["text-align"].strip().lower()
            if al in ("center",):
                st["align"] = "center"
            elif al in ("right", "end"):
                st["align"] = "right"
            elif al in ("justify",):
                st["align"] = "justify"
            elif al in ("left", "start"):
                st["align"] = "left"

        if "line-height" in merged:
            lh = _parse_line_height(merged["line-height"], float(st.get("font_pt", 11.0)))
            if lh:
                st["line_height"] = lh

        if "text-indent" in merged:
            ti = _parse_length_pt(merged["text-indent"], base_pt=float(st.get("font_pt", 11.0)))
            if ti is not None:
                st["text_indent_pt"] = max(-60.0, min(120.0, ti))

        if "text-decoration" in merged or "text-decoration-line" in merged:
            td = (merged.get("text-decoration") or merged.get("text-decoration-line") or "").lower()
            if "underline" in td:
                st["underline"] = True
            if "line-through" in td:
                st["strike"] = True
            if td.strip() == "none":
                st["underline"] = False
                st["strike"] = False

        for key in ("border-left", "border-left-color", "border-left-width"):
            if key in merged and key == "border-left":
                bl = merged["border-left"]
                mw = re.search(r"([\d.]+)\s*(px|pt|em)", bl)
                wpt = 0.0
                if mw:
                    wpt = _parse_length_pt(mw.group(1) + mw.group(2), base_pt=float(st.get("font_pt", 11.0))) or 0.0
                col = None
                for tok in bl.split():
                    c = _parse_color(tok)
                    if c is not None:
                        col = c
                        break
                if wpt > 0 and col and not _is_light(col):
                    st["border_left"] = (max(0.5, min(12.0, wpt)), _hex_color(col, "d0d7de"))
            elif key in merged and "border-left" not in merged:
                if key == "border-left-color":
                    c = _parse_color(merged[key])
                    if c and not _is_light(c) and st.get("border_left"):
                        st["border_left"] = (st["border_left"][0], _hex_color(c))
                elif key == "border-left-width":
                    wpt = _parse_length_pt(merged[key], base_pt=float(st.get("font_pt", 11.0)))
                    if wpt and wpt > 0 and st.get("border_left"):
                        cur = st.get("border_left") or (3.0, self.accent)
                        st["border_left"] = (max(0.5, min(12.0, wpt)), cur[1])

        if "padding-left" in merged or "margin-left" in merged:
            for key in ("padding-left", "margin-left"):
                if key in merged:
                    v = _parse_length_pt(merged[key], base_pt=float(st.get("font_pt", 11.0)))
                    if v is not None:
                        st["indent_left_cm"] = max(0.0, min(4.0, st.get("indent_left_cm", 0.0) + v / 28.3465))
        if "padding-right" in merged or "margin-right" in merged:
            for key in ("padding-right", "margin-right"):
                if key in merged:
                    v = _parse_length_pt(merged[key], base_pt=float(st.get("font_pt", 11.0)))
                    if v is not None:
                        st["indent_right_cm"] = max(0.0, min(4.0, st.get("indent_right_cm", 0.0) + v / 28.3465))
        return st

    # ---------------- header / footer ----------------

    def _setup_header_footer(self):
        sec = self.doc.sections[0]
        try:
            hp = sec.header.paragraphs[0]
            hp.paragraph_format.tab_stops.add_tab_stop(Cm(16.6), WD_TAB_ALIGNMENT.RIGHT)
            left = hp.add_run("HotVault · 网页归档")
            left.font.size = Pt(8)
            left.font.color.rgb = RGBColor(0x8A, 0x94, 0xA6)
            hp.add_run("\t")
            right = hp.add_run((self.source_name or self.site_label or "原文").strip()[:60])
            right.font.size = Pt(8)
            right.font.color.rgb = RGBColor(0x8A, 0x94, 0xA6)
            self._para_bottom_border(hp, "E5E7EB", 4)
        except Exception:
            pass
        try:
            fp = sec.footer.paragraphs[0]
            fp.paragraph_format.tab_stops.add_tab_stop(Cm(16.6), WD_TAB_ALIGNMENT.RIGHT)
            host = ""
            try:
                host = urlparse(self.source_url).hostname or ""
            except Exception:
                host = ""
            txt = f"原文：{self.source_url[:95]}" if self.source_url else "HotVault 归档"
            r1 = fp.add_run(txt)
            r1.font.size = Pt(7.5)
            r1.font.color.rgb = RGBColor(0x9C, 0xA3, 0xAF)
            fp.add_run("\t")
            r2 = fp.add_run("第 ")
            r2.font.size = Pt(8)
            r2.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
            self._add_page_field(fp)
            r3 = fp.add_run(" 页")
            r3.font.size = Pt(8)
            r3.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
            self._para_bottom_border(fp, "000000", 0)
        except Exception:
            pass

    def _para_bottom_border(self, paragraph, color_hex: str, sz: int = 6):
        if sz <= 0:
            return
        ppr = paragraph._p.get_or_add_pPr()
        pbdr = ppr.find(qn("w:pBdr"))
        if pbdr is None:
            pbdr = OxmlElement("w:pBdr")
            ppr.append(pbdr)
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), str(max(2, sz)))
        bottom.set(qn("w:space"), "2")
        bottom.set(qn("w:color"), color_hex)
        pbdr.append(bottom)

    def _para_left_border(self, paragraph, color_hex: str, sz_pt: float, space_pt: float = 6):
        ppr = paragraph._p.get_or_add_pPr()
        pbdr = ppr.find(qn("w:pBdr"))
        if pbdr is None:
            pbdr = OxmlElement("w:pBdr")
            ppr.append(pbdr)
        left = OxmlElement("w:left")
        left.set(qn("w:val"), "single")
        left.set(qn("w:sz"), str(max(2, int(round(sz_pt * 8)))))
        left.set(qn("w:space"), str(int(max(1, min(30, space_pt)))))
        left.set(qn("w:color"), color_hex)
        pbdr.append(left)

    def _para_shading(self, paragraph, fill_hex: str):
        ppr = paragraph._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), fill_hex)
        ppr.append(shd)

    def _run_shading(self, run, fill_hex: str):
        rpr = run._r.get_or_add_rPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), fill_hex)
        rpr.append(shd)

    def _add_page_field(self, paragraph):
        run = paragraph.add_run()
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
        fld1 = OxmlElement("w:fldChar")
        fld1.set(qn("w:fldCharType"), "begin")
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = " PAGE "
        fld2 = OxmlElement("w:fldChar")
        fld2.set(qn("w:fldCharType"), "separate")
        t = OxmlElement("w:t")
        t.text = "1"
        fld3 = OxmlElement("w:fldChar")
        fld3.set(qn("w:fldCharType"), "end")
        run._r.append(fld1)
        run._r.append(instr)
        run._r.append(fld2)
        run._r.append(t)
        run._r.append(fld3)

    # ---------------- fonts / runs ----------------

    def _map_font(self, family: str, text: str, mono: bool = False) -> tuple[str, str]:
        if mono:
            return MONO_FONT, MONO_FONT
        fam = (family or "").strip()
        low = fam.lower()
        generic_map = {
            "serif": "Georgia", "sans-serif": "Arial", "system-ui": "Segoe UI",
            "monospace": MONO_FONT, "cursive": "Georgia", "fantasy": "Georgia",
        }
        if low in generic_map:
            fam = generic_map[low]
        if not fam:
            fam = DEFAULT_FONT
        # 常见网页字体映射到 Windows 可用字体
        alias = {
            "inter": "Segoe UI", "roboto": "Segoe UI", "arial": "Arial", "helvetica": "Arial",
            "times new roman": "Times New Roman", "georgia": "Georgia", "merriweather": "Georgia",
            "pingfang sc": DEFAULT_FONT_EA, "hiragino sans gb": DEFAULT_FONT_EA,
            "noto sans sc": DEFAULT_FONT_EA, "noto sans cjk sc": DEFAULT_FONT_EA,
            "source han sans sc": DEFAULT_FONT_EA, "microsoft yahei": DEFAULT_FONT_EA,
            "微软雅黑": DEFAULT_FONT_EA, "simsun": "宋体", "宋体": "宋体", "simhei": "黑体",
            "consolas": MONO_FONT, "courier new": "Courier New", "menlo": "Consolas",
        }
        fam = alias.get(low, fam)
        # 中文文档：英文字体保留衬线/无衬线选择，中文字体统一可用的微软雅黑/宋体
        ea = DEFAULT_FONT_EA
        if any("\u4e00" <= ch <= "\u9fff" for ch in (text or "")):
            if low in ("宋体", "simsun", "songti sc", "noto serif sc", "noto serif cjk sc"):
                ea = "宋体"
            elif "serif" in low and low not in ("sans-serif",):
                ea = "宋体"
            else:
                ea = DEFAULT_FONT_EA
        else:
            ea = fam if fam in ("宋体", DEFAULT_FONT_EA, "黑体") else DEFAULT_FONT_EA
        return fam, ea

    def _apply_run_style(self, run, text: str, st: dict[str, Any], *, hyperlink: bool = False):
        fam, ea = self._map_font(st.get("font_family", DEFAULT_FONT), text, bool(st.get("mono")))
        run.font.name = fam
        run.font.size = Pt(float(st.get("font_pt", 11.0)))
        try:
            rpr = run._r.get_or_add_rPr()
            rfonts = rpr.find(qn("w:rFonts"))
            if rfonts is None:
                rfonts = OxmlElement("w:rFonts")
                rpr.insert(0, rfonts)
            rfonts.set(qn("w:ascii"), fam)
            rfonts.set(qn("w:hAnsi"), fam)
            rfonts.set(qn("w:eastAsia"), ea)
        except Exception:
            pass
        run.bold = bool(st.get("bold"))
        run.italic = bool(st.get("italic"))
        run.underline = True if hyperlink else bool(st.get("underline"))
        run.font.strike = bool(st.get("strike"))
        if st.get("sup"):
            run.font.superscript = True
        if st.get("sub"):
            run.font.subscript = True
        col = (0x1A, 0x56, 0xC4) if hyperlink else st.get("color")
        if isinstance(col, tuple):
            run.font.color.rgb = RGBColor(*col)
        bg = st.get("background")
        if isinstance(bg, tuple):
            try:
                self._run_shading(run, _hex_color(bg))
            except Exception:
                pass

    def _add_text_run(self, paragraph, text: str, st: dict[str, Any], *, hyperlink: bool = False):
        if not text:
            return None
        run = paragraph.add_run(text)
        self._apply_run_style(run, text, st, hyperlink=hyperlink)
        # 清理空文本 run
        return run

    def _add_hyperlink(self, paragraph, text: str, url: str, st: dict[str, Any]):
        if not url or not text:
            return
        try:
            r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
            hl = OxmlElement("w:hyperlink")
            hl.set(qn("r:id"), r_id)
            run = paragraph.add_run(text)
            self._apply_run_style(run, text, st, hyperlink=True)
            paragraph._p.remove(run._r)
            hl.append(run._r)
            paragraph._p.append(hl)
            self.stats["links"] += 1
        except Exception:
            self._add_text_run(paragraph, text, st, hyperlink=False)

    # ---------------- text normalize ----------------

    def _clean_text(self, s: str, pre: bool = False) -> str:
        s = (s or "").replace("\xa0", " ").replace("\u200b", "")
        if pre:
            return s
        return re.sub(r"[ \t\r\n\f\v]+", " ", s)

    def _paragraph_has_text(self, p) -> bool:
        try:
            return bool("".join(r.text for r in p.runs).strip() or p._p.findall(".//" + qn("w:t")))
        except Exception:
            return bool(p.text.strip())

    # ---------------- paragraph factory ----------------

    def _new_paragraph(self, container, st: dict[str, Any], *, space_before: float = 0.0, space_after: float = 6.0,
                       line_default: float = 1.58, align_default: str = "left", keep_next: bool = False):
        p = container.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(space_before)
        pf.space_after = Pt(space_after)
        lh = st.get("line_height")
        try:
            pf.line_spacing = float(lh) if lh else float(line_default)
        except Exception:
            pf.line_spacing = float(line_default)
        al = st.get("align") or align_default
        pf.alignment = {
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
            "left": WD_ALIGN_PARAGRAPH.LEFT,
        }.get(al, WD_ALIGN_PARAGRAPH.LEFT)
        if st.get("text_indent_pt") is not None:
            try:
                pf.first_line_indent = Pt(float(st["text_indent_pt"]))
            except Exception:
                pass
        base_left = float(st.get("indent_left_cm") or 0.0)
        base_right = float(st.get("indent_right_cm") or 0.0)
        if base_left > 0:
            pf.left_indent = Cm(base_left)
        if base_right > 0:
            pf.right_indent = Cm(base_right)
        if st.get("background"):
            try:
                self._para_shading(p, _hex_color(st["background"], "F6F8FA"))
            except Exception:
                pass
        bl = st.get("border_left")
        if bl:
            try:
                wpt, col = bl
                self._para_left_border(p, col, wpt)
                if base_left <= 0:
                    pf.left_indent = Cm(0.35)
            except Exception:
                pass
        pf.keep_with_next = bool(keep_next)
        self.stats["paragraphs"] += 1
        return p

    # ---------------- inline rendering ----------------

    def _render_inline_node(self, node, paragraph, st: dict[str, Any]):
        if isinstance(node, NavigableString):
            if node.__class__.__name__ in ("Comment", "Doctype", "ProcessingInstruction", "CData"):
                return
            txt = self._clean_text(str(node))
            if not txt:
                return
            if not txt.strip():
                # 只在段中已有内容时保留一个词间空格
                if paragraph._p.findall(".//" + qn("w:t")):
                    self._add_text_run(paragraph, " ", st)
                return
            self._add_text_run(paragraph, txt, st)
            return
        if not isinstance(node, Tag):
            return
        tag = node.name.lower()
        if tag in SKIP_TAGS:
            return
        if tag == "br":
            paragraph.add_run().add_break()
            return
        if tag == "img":
            return  # 图片由块级渲染统一插入，保证居中与顺序
        if tag in ("ul", "ol", "table", "blockquote", "pre", "figure", "h1", "h2", "h3", "h4", "h5", "h6", "div", "p", "hr"):
            return
        child_st = self._compute_style(node, st)
        if tag in ("strong", "b"):
            child_st["bold"] = True
        elif tag in ("em", "i", "cite", "var"):
            child_st["italic"] = True
        elif tag in ("u", "ins"):
            child_st["underline"] = True
        elif tag in ("s", "strike", "del"):
            child_st["strike"] = True
        elif tag == "mark":
            child_st["background"] = (255, 235, 59)
        elif tag in ("code", "kbd", "samp", "tt"):
            child_st["mono"] = True
            child_st["font_family"] = MONO_FONT
            child_st["font_ea"] = MONO_FONT
            child_st["font_pt"] = max(8.0, float(child_st.get("font_pt", 11.0)) * 0.92)
            if not child_st.get("background"):
                child_st["background"] = (243, 244, 246)
        elif tag == "small":
            child_st["font_pt"] = max(7.0, float(child_st.get("font_pt", 11.0)) * 0.85)
        elif tag == "sup":
            child_st["sup"] = True
            child_st["font_pt"] = max(7.0, float(child_st.get("font_pt", 11.0)) * 0.75)
        elif tag == "sub":
            child_st["sub"] = True
            child_st["font_pt"] = max(7.0, float(child_st.get("font_pt", 11.0)) * 0.75)
        elif tag == "font":
            c = node.get("color")
            if c:
                rgb = _parse_color(c)
                if rgb and not _is_light(rgb):
                    child_st["color"] = rgb
            sz = node.get("size")
            if sz:
                try:
                    child_st["font_pt"] = max(7.0, min(40.0, float(sz)))
                except Exception:
                    pass
        if tag == "a" and node.get("href"):
            href = str(node.get("href") or "").strip()
            text = self._clean_text(node.get_text(" ", strip=True))
            if href.lower().startswith(("http://", "https://", "mailto:")) and text:
                self._add_hyperlink(paragraph, text, href, child_st)
                return
            # 非 http 链接，按普通文字渲染
            for child in node.children:
                self._render_inline_node(child, paragraph, child_st)
            return
        for child in node.children:
            self._render_inline_node(child, paragraph, child_st)

    # ---------------- images ----------------

    def _norm_url(self, url: str) -> str:
        return (url or "").strip().split("#")[0]

    def _find_local_image(self, src: str) -> Path | None:
        if not src:
            return None
        if src.startswith("file://"):
            try:
                p = Path(src[7:])
                if p.exists():
                    return p
            except Exception:
                pass
        if not src.startswith(("http://", "https://")):
            p = Path(src)
            if p.exists():
                return p
        for key in (src, self._norm_url(src), src.split("?")[0]):
            p = self.image_map.get(key)
            if p and Path(p).exists():
                return Path(p)
        # 按文件名兜底
        try:
            name = Path(urlparse(src).path).name
        except Exception:
            name = ""
        if name:
            for k, v in self.image_map.items():
                try:
                    if Path(str(v)).name == name and Path(v).exists():
                        return Path(v)
                except Exception:
                    continue
        return None

    def _load_image_bytes(self, src: str) -> tuple[bytes | None, str]:
        p = self._find_local_image(src)
        if p:
            try:
                return p.read_bytes(), p.name
            except Exception:
                pass
        if not src.startswith(("http://", "https://")):
            return None, ""
        try:
            headers = {"User-Agent": UA, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"}
            if self.referer:
                try:
                    headers["Referer"] = self.referer
                except Exception:
                    pass
            r = requests.get(src, headers=headers, timeout=15, stream=True)
            if r.status_code != 200:
                return None, ""
            data = r.content
            if len(data) > 25 * 1024 * 1024:
                return None, ""
            if self.cache_dir:
                try:
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    ext = Path(urlparse(src).path).suffix or ".img"
                    if len(ext) > 6:
                        ext = ".img"
                    fn = hashlib.sha1(src.encode("utf-8", "ignore")).hexdigest()[:16] + ext
                    (self.cache_dir / fn).write_bytes(data)
                except Exception:
                    pass
            return data, Path(urlparse(src).path).name
        except Exception:
            return None, ""

    def _prepare_image(self, data: bytes) -> tuple[io.BytesIO | None, int, int]:
        try:
            im = PILImage.open(io.BytesIO(data))
            im.load()
            w, h = im.size
            if w < 8 or h < 8:
                return None, 0, 0
            fmt = (im.format or "").upper()
            # 超宽图缩小，控制 docx 体积
            max_px = 1800
            if max(w, h) > max_px:
                scale = max_px / float(max(w, h))
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), PILImage.LANCZOS)
                w, h = im.size
            out = io.BytesIO()
            if fmt in ("JPEG", "JPG"):
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                im.save(out, format="JPEG", quality=86, optimize=True)
            elif fmt == "PNG":
                if im.mode == "P" or im.mode == "RGBA":
                    pass
                im.save(out, format="PNG", optimize=True)
            elif fmt == "GIF":
                im.seek(0)
                im.convert("RGBA").save(out, format="PNG")
            elif fmt in ("BMP", "TIFF", "WEBP", "AVIF", "ICO"):
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    bg = PILImage.new("RGB", im.size, (255, 255, 255))
                    bg.paste(im, mask=im.split()[-1] if im.mode == "RGBA" else None)
                    im = bg
                else:
                    im = im.convert("RGB")
                im.save(out, format="JPEG", quality=88)
            else:
                # 未知格式（如 .img 实际是 JPEG/PNG，PIL 已识别 fmt）；不是图片则放弃
                if im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGB")
                im.convert("RGB").save(out, format="JPEG", quality=86)
            out.seek(0)
            return out, w, h
        except Exception:
            return None, 0, 0

    def _add_image_block(self, container, src: str, alt: str, st: dict[str, Any] | None = None):
        st = st or self.base_style or self._default_style()
        data, name = self._load_image_bytes(src)
        if not data:
            self.stats["image_failed"] += 1
            p = container.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(f"［图片未能载入：{alt or name or '原图'}］")
            r.font.size = Pt(9)
            r.font.color.rgb = RGBColor(0x9C, 0xA3, 0xAF)
            r.italic = True
            p.paragraph_format.space_after = Pt(8)
            return
        bio, w, h = self._prepare_image(data)
        if not bio:
            self.stats["image_failed"] += 1
            return
        max_w_cm = 15.6
        natural_cm = w / 96.0 * 2.54
        width_cm = min(max_w_cm, natural_cm)
        if width_cm < 3.2:
            width_cm = 3.2
        p = container.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(4)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.keep_with_next = bool(alt and False)
        try:
            run = p.add_run()
            run.add_picture(bio, width=Cm(width_cm))
            self.stats["images"] += 1
        except Exception:
            self.stats["image_failed"] += 1
            return
        if alt:
            alt_clean = self._clean_text(alt).strip(" .。")
            cap_p = container.add_paragraph()
            cap_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            cap_p.paragraph_format.space_after = Pt(10)
            cap_r = cap_p.add_run(alt_clean[:160])
            cap_r.font.size = Pt(8.5)
            cap_r.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
            cap_r.italic = True

    def _add_gallery_images(self, container):
        if not self.gallery_paths:
            return
        shown = 0
        for pth in self.gallery_paths:
            try:
                if not Path(pth).exists():
                    continue
            except Exception:
                continue
            if shown == 0:
                hp = container.add_paragraph()
                hp.paragraph_format.space_before = Pt(10)
                hp.paragraph_format.space_after = Pt(4)
                hr = hp.add_run("页面配图")
                hr.bold = True
                hr.font.size = Pt(11)
                hr.font.color.rgb = RGBColor(0x37, 0x41, 0x51)
                self._para_bottom_border(hp, "E5E7EB", 4)
            self._add_image_block(container, str(pth), "", self.base_style)
            shown += 1
            if shown >= 12:
                break

    # ---------------- blocks ----------------

    def _is_block_tag(self, node: Tag) -> bool:
        return node.name.lower() in BLOCK_TAGS

    def _has_block_child(self, node: Tag) -> bool:
        for c in node.children:
            if isinstance(c, Tag) and c.name.lower() in BLOCK_TAGS and c.name.lower() not in ("a", "span"):
                return True
        return False

    def _render_children(self, container, parent: Tag, parent_st: dict[str, Any]):
        inline_buf: list = []

        def flush():
            if not inline_buf:
                return
            nodes = list(inline_buf)
            inline_buf.clear()
            has_visible = any(
                (isinstance(n, NavigableString) and self._clean_text(str(n)).strip()) or
                (isinstance(n, Tag) and n.name.lower() not in ("img",) and self._clean_text(n.get_text(" ", strip=True)))
                for n in nodes
            )
            imgs = []
            for n in nodes:
                if isinstance(n, Tag):
                    if n.name.lower() == "img":
                        imgs.append(n)
                    else:
                        imgs.extend(n.find_all("img"))
            if has_visible:
                p = self._new_paragraph(container, parent_st, space_after=7.0, line_default=1.62)
                for n in nodes:
                    self._render_inline_node(n, p, parent_st)
                if not self._paragraph_has_text(p):
                    try:
                        p._element.getparent().remove(p._element)
                    except Exception:
                        pass
                    self.stats["paragraphs"] -= 1
            for im in imgs:
                src = im.get("src") or im.get("data-src") or im.get("data-original") or ""
                alt = im.get("alt") or im.get("title") or ""
                self._add_image_block(container, src, alt, parent_st)

        for child in parent.children:
            if isinstance(child, NavigableString):
                if self._clean_text(str(child)).strip():
                    inline_buf.append(child)
                continue
            if not isinstance(child, Tag):
                continue
            tag = child.name.lower()
            if tag in SKIP_TAGS:
                continue
            if tag == "img":
                flush()
                self._add_image_block(container, child.get("src") or "", child.get("alt") or "", parent_st)
                continue
            if tag in BLOCK_TAGS:
                flush()
                self._render_block(child, container, parent_st)
                continue
            if tag in INLINE_SEMANTIC:
                inline_buf.append(child)
                continue
            # 未知标签按行内处理
            inline_buf.append(child)
        flush()

    def _render_block(self, node: Tag, container, parent_st: dict[str, Any]):
        if not isinstance(node, Tag):
            return
        tag = node.name.lower()
        if tag in SKIP_TAGS:
            return
        if node.get("hidden") is not None or str(node.get("aria-hidden") or "").lower() == "true":
            return
        st = self._compute_style(node, parent_st)
        # 隐藏节点
        style_attr = str(node.get("style") or "").lower().replace(" ", "")
        if "display:none" in style_attr or "visibility:hidden" in style_attr:
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._render_heading(node, container, st, tag)
            return
        if tag == "p":
            if self._has_block_child(node):
                self._render_children(container, node, st)
                return
            self._render_paragraph_node(node, container, st)
            return
        if tag in ("div", "section", "article", "main", "header", "aside", "address", "center"):
            if self._has_block_child(node):
                # 纯包装层：仅传递样式
                self._render_children(container, node, st)
            else:
                self._render_paragraph_node(node, container, st)
            return
        if tag == "blockquote":
            self._render_blockquote(node, container, st)
            return
        if tag == "pre":
            self._render_pre(node, container, st)
            return
        if tag in ("ul", "ol"):
            self._render_list(node, container, st, level=0)
            return
        if tag == "table":
            self._render_table(node, container, st)
            return
        if tag == "figure":
            self._render_figure(node, container, st)
            return
        if tag == "figcaption":
            self._render_figcaption(node, container, st)
            return
        if tag == "hr":
            p = container.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(6)
            self._para_bottom_border(p, "D0D7DE", 6)
            return
        if tag == "details":
            for child in node.children:
                if isinstance(child, Tag) and child.name.lower() == "summary":
                    sst = dict(st)
                    sst["bold"] = True
                    p = self._new_paragraph(container, sst, space_before=6, space_after=3)
                    for cc in child.children:
                        self._render_inline_node(cc, p, sst)
                elif isinstance(child, Tag):
                    self._render_block(child, container, st)
                elif isinstance(child, NavigableString) and self._clean_text(str(child)).strip():
                    p = self._new_paragraph(container, st, space_after=4)
                    self._render_inline_node(child, p, st)
            return
        if tag == "summary":
            sst = dict(st); sst["bold"] = True
            p = self._new_paragraph(container, sst, space_before=6, space_after=3)
            for cc in node.children:
                self._render_inline_node(cc, p, sst)
            return
        if tag == "dt":
            dst = dict(st); dst["bold"] = True
            p = self._new_paragraph(container, dst, space_before=4, space_after=2)
            for cc in node.children:
                self._render_inline_node(cc, p, dst)
            return
        if tag == "dd":
            dst = dict(st); dst["indent_left_cm"] = max(0.75, float(st.get("indent_left_cm") or 0))
            p = self._new_paragraph(container, dst, space_after=5)
            for cc in node.children:
                self._render_inline_node(cc, p, dst)
            return
        if tag == "li":
            self._render_paragraph_node(node, container, st)
            return
        # 未知块：当容器继续渲染
        if self._has_block_child(node):
            self._render_children(container, node, st)
        else:
            self._render_paragraph_node(node, container, st)

    def _is_title_duplicate(self, node: Tag) -> bool:
        if node.name.lower() not in ("h1",):
            return False
        txt = self._clean_text(node.get_text(" ", strip=True)).strip().lower()
        if not txt or not self.title:
            return False
        t = self._clean_text(self.title).strip().lower()
        return txt == t or (len(t) > 18 and (txt in t or t in txt))

    def _render_heading(self, node: Tag, container, st: dict[str, Any], tag: str):
        if self._is_title_duplicate(node):
            return
        # 默认视觉层级
        defaults = {"h1": (19.0, 14, 6), "h2": (16.0, 12, 5), "h3": (14.0, 10, 4),
                    "h4": (12.5, 8, 3), "h5": (11.5, 6, 2), "h6": (11.0, 6, 2)}
        size, sb, sa = defaults.get(tag, (12.0, 8, 4))
        hst = dict(st)
        # 若 CSS 没显式指定字号（由 _compute_style 继承自 body），使用标题默认字号
        if abs(float(hst.get("font_pt", 11.0)) - float(self.base_style.get("font_pt", 11.0))) < 0.1:
            hst["font_pt"] = size
        hst["bold"] = True
        if not hst.get("color") or hst.get("color") == DEFAULT_TEXT:
            hst["color"] = (17, 24, 39)
        p = self._new_paragraph(container, hst, space_before=sb, space_after=sa, line_default=1.35, keep_next=True)
        for child in node.children:
            self._render_inline_node(child, p, hst)
        if not self._paragraph_has_text(p):
            for im in node.find_all("img"):
                self._add_image_block(container, im.get("src") or "", im.get("alt") or "", hst)
            try:
                p._element.getparent().remove(p._element)
                self.stats["paragraphs"] -= 1
            except Exception:
                pass
            return
        if tag in ("h1", "h2"):
            self._para_bottom_border(p, "D9DEE6", 4)

    def _render_paragraph_node(self, node: Tag, container, st: dict[str, Any]):
        imgs = node.find_all("img")
        # 先收集可见文字
        has_text = bool(self._clean_text(node.get_text(" ", strip=True)))
        if has_text:
            p = self._new_paragraph(container, st, space_after=7.0, line_default=1.62)
            for child in node.children:
                self._render_inline_node(child, p, st)
            if not self._paragraph_has_text(p):
                try:
                    p._element.getparent().remove(p._element)
                    self.stats["paragraphs"] -= 1
                except Exception:
                    pass
        for im in imgs:
            self._add_image_block(container, im.get("src") or im.get("data-src") or "",
                                  im.get("alt") or "", st)

    def _render_blockquote(self, node: Tag, container, st: dict[str, Any]):
        qst = dict(st)
        # 引用块默认样式：浅灰底 + 主题色左边线 + 缩进
        if not qst.get("background"):
            qst["background"] = (244, 246, 249)
        if not qst.get("border_left"):
            qst["border_left"] = (3.2, self.accent.lstrip("#"))
        qst["indent_left_cm"] = max(0.45, float(qst.get("indent_left_cm") or 0.0))
        qst["indent_right_cm"] = max(0.2, float(qst.get("indent_right_cm") or 0.0))
        # 引用里的文字若未显式设色，压深一点
        if not qst.get("color"):
            qst["color"] = (55, 65, 81)
        if self._has_block_child(node):
            self._render_children(container, node, qst)
        else:
            p = self._new_paragraph(container, qst, space_before=4, space_after=8, line_default=1.55)
            for child in node.children:
                self._render_inline_node(child, p, qst)
            if not self._paragraph_has_text(p):
                try:
                    p._element.getparent().remove(p._element)
                    self.stats["paragraphs"] -= 1
                except Exception:
                    pass
        # 引用块图片
        for im in node.find_all("img"):
            if self._has_block_child(node) and im.find_parent(["p", "figure"]) is not None:
                continue
            self._add_image_block(container, im.get("src") or "", im.get("alt") or "", qst)

    def _render_pre(self, node: Tag, container, st: dict[str, Any]):
        text = node.get_text("\n") if hasattr(node, "get_text") else node.get_text()
        text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
        text = re.sub(r"\n{3,}", "\n\n", text).strip("\n")
        if not text.strip():
            return
        p = container.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(6)
        pf.space_after = Pt(8)
        pf.line_spacing = 1.15
        pf.left_indent = Cm(0.2)
        pf.right_indent = Cm(0.1)
        try:
            self._para_shading(p, "F6F8FA")
            self._para_left_border(p, "C9D1D9", 1.5, 4)
        except Exception:
            pass
        stc = dict(st)
        stc["font_family"] = MONO_FONT
        stc["font_ea"] = MONO_FONT
        stc["mono"] = True
        stc["font_pt"] = 9.0
        stc["color"] = (36, 41, 47)
        stc["background"] = None
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if i > 0:
                p.add_run().add_break()
            if line:
                self._add_text_run(p, line, stc)
        self.stats["paragraphs"] += 1

    def _render_list(self, node: Tag, container, st: dict[str, Any], level: int = 0):
        ordered = node.name.lower() == "ol"
        try:
            start = int(node.get("start") or 1)
        except Exception:
            start = 1
        idx = 0
        bullets = ["•", "◦", "▪", "·"]
        for child in node.children:
            if not isinstance(child, Tag) or child.name.lower() != "li":
                continue
            li = child
            lst = self._compute_style(li, st)
            lst.pop("background", None)  # li 背景一般不需要整段着色
            prefix = f"{start + idx}." if ordered else bullets[min(level, len(bullets) - 1)]
            idx += 1
            self._render_li(li, container, lst, prefix, level)

    def _render_li(self, li: Tag, container, st: dict[str, Any], prefix: str, level: int):
        left_cm = 0.72 + 0.62 * level
        hanging_cm = 0.45
        lst = dict(st)
        lst["indent_left_cm"] = 0.0  # 用自定义缩进覆盖
        lst["indent_right_cm"] = 0.0
        lst.pop("border_left", None)
        lst.pop("background", None)
        p = container.add_paragraph()
        pf = p.paragraph_format
        pf.left_indent = Cm(left_cm)
        pf.first_line_indent = Cm(-hanging_cm)
        pf.space_before = Pt(0)
        pf.space_after = Pt(3)
        pf.line_spacing = float(lst.get("line_height") or 1.55)
        self.stats["paragraphs"] += 1
        # 前缀
        pre_st = dict(lst)
        pre_st["color"] = (90, 100, 115)
        pre_st["font_pt"] = float(lst.get("font_pt", 11.0))
        self._add_text_run(p, prefix + " ", pre_st)

        first = True
        current = p
        nested_lists = []
        other_blocks = []
        for ch in li.children:
            if isinstance(ch, Tag) and ch.name.lower() in ("ul", "ol"):
                nested_lists.append(ch)
                continue
            if isinstance(ch, Tag) and ch.name.lower() in ("p", "div"):
                if ch.name.lower() == "div" and self._has_block_child(ch):
                    other_blocks.append(ch)
                    continue
                # li 里的段落/行内块：直接并入当前段落，保留行内格式
                for sub in ch.children:
                    self._render_inline_node(sub, current, lst)
                continue
            if isinstance(ch, Tag) and ch.name.lower() in BLOCK_TAGS and ch.name.lower() not in ("span",):
                other_blocks.append(ch)
                continue
            self._render_inline_node(ch, current, lst)
        # 嵌套列表
        for nl in nested_lists:
            self._render_list(nl, container, st, level=level + 1)
        for bl in other_blocks:
            self._render_block(bl, container, st)

    def _render_figure(self, node: Tag, container, st: dict[str, Any]):
        imgs = node.find_all("img")
        for im in imgs:
            src = im.get("src") or im.get("data-src") or im.get("data-original") or ""
            alt = im.get("alt") or im.get("title") or ""
            self._add_image_block(container, src, alt, st)
        for cap in node.find_all("figcaption"):
            self._render_figcaption(cap, container, st)

    def _render_figcaption(self, node: Tag, container, st: dict[str, Any]):
        txt = self._clean_text(node.get_text(" ", strip=True))
        if not txt:
            return
        cst = dict(st)
        cst["font_pt"] = 9.0
        cst["italic"] = True
        cst["color"] = (107, 114, 128)
        cst["align"] = "center"
        p = self._new_paragraph(container, cst, space_before=0, space_after=8, line_default=1.35, align_default="center")
        for child in node.children:
            self._render_inline_node(child, p, cst)

    # ---------------- tables ----------------

    def _set_cell_shading(self, cell, fill_hex: str):
        tcpr = cell._tc.get_or_add_tcPr()
        shd = tcpr.find(qn("w:shd"))
        if shd is None:
            shd = OxmlElement("w:shd")
            tcpr.append(shd)
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), fill_hex)

    def _set_table_borders(self, table, color_hex: str = "D0D7DE", sz: int = 4):
        tbl = table._tbl
        tbl_pr = tbl.tblPr
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            el = OxmlElement(f"w:{edge}")
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), str(sz))
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), color_hex)
            borders.append(el)
        old = tbl_pr.find(qn("w:tblBorders"))
        if old is not None:
            tbl_pr.remove(old)
        tbl_pr.append(borders)

    def _set_cell_margins(self, cell, top: int = 70, bottom: int = 70, left: int = 100, right: int = 100):
        tcpr = cell._tc.get_or_add_tcPr()
        mar = OxmlElement("w:tcMar")
        for name, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
            node = OxmlElement(f"w:{name}")
            node.set(qn("w:w"), str(val))
            node.set(qn("w:type"), "dxa")
            mar.append(node)
        tcpr.append(mar)

    def _render_table(self, node: Tag, container, st: dict[str, Any]):
        rows_data: list[list[dict]] = []
        for tr in node.find_all("tr"):
            # 只处理属于当前表格的行
            par = tr.find_parent("table")
            if par is not node:
                continue
            cells = []
            for cell in tr.find_all(["td", "th"], recursive=False):
                try:
                    cs = max(1, min(12, int(cell.get("colspan") or 1)))
                except Exception:
                    cs = 1
                try:
                    rs = max(1, min(40, int(cell.get("rowspan") or 1)))
                except Exception:
                    rs = 1
                cells.append({"node": cell, "cs": cs, "rs": rs,
                              "header": cell.name.lower() == "th"})
            if cells:
                rows_data.append(cells)
        if not rows_data:
            return
        n_rows = len(rows_data)
        max_cols = max(sum(c["cs"] for c in row) for row in rows_data)
        if max_cols <= 0:
            return
        # 布局占位
        placements = []
        used = set()
        for r, row in enumerate(rows_data):
            col = 0
            for c in row:
                while (r, col) in used:
                    col += 1
                cs, rs = c["cs"], c["rs"]
                if col + cs > max_cols:
                    cs = max(1, max_cols - col)
                for dr in range(rs):
                    for dc in range(cs):
                        if r + dr < n_rows:
                            used.add((r + dr, col + dc))
                placements.append({"r": r, "c": col, "cs": cs, "rs": rs, "node": c["node"], "header": c["header"]})
                col += cs
        try:
            table = container.add_table(rows=n_rows, cols=max_cols)
        except Exception:
            self._render_table_fallback(node, container, st)
            return
        self.stats["tables"] += 1
        try:
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.autofit = True
            self._set_table_borders(table, "D0D7DE", 4)
        except Exception:
            pass
        # 合并单元格
        for pl in placements:
            if pl["cs"] > 1 or pl["rs"] > 1:
                try:
                    r2 = min(n_rows - 1, pl["r"] + pl["rs"] - 1)
                    c2 = min(max_cols - 1, pl["c"] + pl["cs"] - 1)
                    a = table.cell(pl["r"], pl["c"])
                    b = table.cell(r2, c2)
                    a.merge(b)
                except Exception:
                    pass
        rendered = set()
        for pl in placements:
            key = (pl["r"], pl["c"])
            if key in rendered:
                continue
            rendered.add(key)
            try:
                cell = table.cell(pl["r"], pl["c"])
            except Exception:
                continue
            cnode = pl["node"]
            cst = self._compute_style(cnode, st)
            cst["font_pt"] = min(float(cst.get("font_pt", 10.0)), 10.5)
            cst["line_height"] = cst.get("line_height") or 1.38
            cst["background"] = None
            cst["border_left"] = None
            cst["indent_left_cm"] = 0.0
            cst["indent_right_cm"] = 0.0
            cst["text_indent_pt"] = None
            if pl["header"]:
                cst["bold"] = True
                cst["align"] = "left"
            # 单元格底色
            bg = cst.get("color")  # placeholder
            cell_bg = None
            # 重新从 css 取背景（_compute_style 已放到 st['background']，上面清掉了）
            tmp = self._compute_style(cnode, st)
            if tmp.get("background"):
                cell_bg = _hex_color(tmp["background"])
            elif pl["header"]:
                cell_bg = "EEF2F7"
            if cell_bg:
                try:
                    self._set_cell_shading(cell, cell_bg)
                except Exception:
                    pass
            try:
                self._set_cell_margins(cell)
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            except Exception:
                pass
            self._fill_cell(cell, cnode, cst)

    def _render_table_fallback(self, node: Tag, container, st: dict[str, Any]):
        for tr in node.find_all("tr"):
            cells = [self._clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["td", "th"], recursive=False)]
            if not cells:
                continue
            p = self._new_paragraph(container, st, space_after=3)
            self._add_text_run(p, " ｜ ".join(cells), st)

    def _fill_cell(self, cell, cnode: Tag, st: dict[str, Any]):
        # 使用 cell 自带的首个空段落，避免多余空行；后续段落正常追加
        state = {"first_used": False}
        first_p = cell.paragraphs[0]

        def add_para(style, **kwargs):
            if not state["first_used"]:
                state["first_used"] = True
                for r in list(first_p.runs):
                    try:
                        r._r.getparent().remove(r._r)
                    except Exception:
                        pass
                p = first_p
                pf = p.paragraph_format
                pf.space_before = Pt(kwargs.get("space_before", 0))
                pf.space_after = Pt(kwargs.get("space_after", 3))
                pf.line_spacing = float(style.get("line_height") or 1.38)
                al = style.get("align") or "left"
                pf.alignment = {"center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT,
                                "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}.get(al, WD_ALIGN_PARAGRAPH.LEFT)
                self.stats["paragraphs"] += 1
                return p
            return self._new_paragraph(cell, style, space_before=kwargs.get("space_before", 0),
                                       space_after=kwargs.get("space_after", 3), line_default=1.38)

        outer = self

        class _CellContainer:
            def __init__(self, cell_obj, st_obj):
                self.cell = cell_obj
                self.st = st_obj

            def add_paragraph(self):
                return add_para(self.st)

            def add_table(self, rows, cols):
                if not state["first_used"]:
                    state["first_used"] = True
                    try:
                        first_p._element.getparent().remove(first_p._element)
                    except Exception:
                        pass
                return self.cell.add_table(rows, cols)

        cc = _CellContainer(cell, st)
        # 渲染单元格内容
        children = [c for c in cnode.children if not (isinstance(c, Tag) and c.name.lower() in SKIP_TAGS)]
        has_block = any(isinstance(c, Tag) and c.name.lower() in ("p", "div", "ul", "ol", "blockquote", "table", "pre", "figure") for c in children)
        if has_block:
            for ch in children:
                if isinstance(ch, NavigableString):
                    txt = self._clean_text(str(ch))
                    if txt.strip():
                        p = add_para(st, space_after=2)
                        self._add_text_run(p, txt, st)
                elif isinstance(ch, Tag):
                    if ch.name.lower() in ("ul", "ol"):
                        # 列表在单元格中简化成带项目符号的行
                        for li in ch.find_all("li", recursive=False):
                            ltxt = self._clean_text(li.get_text(" ", strip=True))
                            if ltxt:
                                p = add_para(st, space_after=2)
                                self._add_text_run(p, ("• " if ch.name.lower() == "ul" else "· ") + ltxt, st)
                    elif ch.name.lower() == "img":
                        self._add_image_block(cc, ch.get("src") or "", ch.get("alt") or "", st)
                    elif ch.name.lower() in BLOCK_TAGS:
                        self._render_block(ch, cc, st)
                    else:
                        p = add_para(st, space_after=2)
                        self._render_inline_node(ch, p, st)
        else:
            p = add_para(st, space_after=2)
            for ch in children:
                if isinstance(ch, Tag) and ch.name.lower() == "img":
                    continue
                self._render_inline_node(ch, p, st)
            for im in cnode.find_all("img"):
                src = im.get("src") or ""
                if src:
                    self._add_image_block(cc, src, im.get("alt") or "", st)

    # ---------------- title block & build ----------------

    def _add_hyperlink_simple(self, paragraph, text: str, url: str, size_pt: float = 8.5):
        st = dict(self.base_style or self._default_style())
        st.update({"font_pt": size_pt, "color": (26, 86, 196), "underline": True})
        self._add_hyperlink(paragraph, text, url, st)

    def add_title_block(self):
        # 来源小标签
        try:
            p0 = self.doc.add_paragraph()
            p0.paragraph_format.space_before = Pt(0)
            p0.paragraph_format.space_after = Pt(3)
            kicker = (self.source_name or self.site_label or "网页归档").strip()
            if self.site_label and self.site_label.lower() not in kicker.lower():
                kicker = f"{kicker} · {self.site_label}"
            r0 = p0.add_run(kicker[:80])
            r0.font.size = Pt(8.5)
            r0.bold = True
            r0.font.color.rgb = RGBColor.from_string(self.accent.lstrip("#").upper())
            try:
                r0.font.name = "Segoe UI"
            except Exception:
                pass
        except Exception:
            pass
        # 标题
        t = self.title or "未命名页面"
        size = 23.0 if len(t) <= 42 else (20.0 if len(t) <= 78 else 17.5)
        pt = self.doc.add_paragraph()
        pt.paragraph_format.space_before = Pt(2)
        pt.paragraph_format.space_after = Pt(6)
        pt.paragraph_format.line_spacing = 1.22
        tr = pt.add_run(t)
        tr.bold = True
        tr.font.size = Pt(size)
        tr.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
        fam, ea = self._map_font(self.base_style.get("font_family", DEFAULT_FONT), t, False)
        try:
            tr.font.name = fam
            rpr = tr._r.get_or_add_rPr()
            rfonts = rpr.find(qn("w:rFonts"))
            if rfonts is None:
                rfonts = OxmlElement("w:rFonts")
                rpr.insert(0, rfonts)
            rfonts.set(qn("w:eastAsia"), ea)
            rfonts.set(qn("w:ascii"), fam)
            rfonts.set(qn("w:hAnsi"), fam)
        except Exception:
            pass
        # 元数据行
        meta_bits = []
        src_txt = self.source_name or self.site_label or ""
        if self.site_label and self.site_label != src_txt:
            src_txt = f"{src_txt}（{self.site_label}）" if src_txt else self.site_label
        if src_txt:
            meta_bits.append(f"来源：{src_txt}")
        if self.author:
            meta_bits.append(f"作者：{self.author}")
        if self.published_at:
            meta_bits.append(f"发布时间：{self.published_at}")
        if self.fetched_at:
            meta_bits.append(f"抓取时间：{self.fetched_at}")
        if meta_bits:
            pm = self.doc.add_paragraph()
            pm.paragraph_format.space_before = Pt(0)
            pm.paragraph_format.space_after = Pt(2)
            rm = pm.add_run("  ·  ".join(meta_bits))
            rm.font.size = Pt(8.5)
            rm.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
        if self.source_url:
            pl = self.doc.add_paragraph()
            pl.paragraph_format.space_before = Pt(0)
            pl.paragraph_format.space_after = Pt(8)
            rlab = pl.add_run("原文链接：")
            rlab.font.size = Pt(8.5)
            rlab.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
            self._add_hyperlink_simple(pl, self.source_url, self.source_url, 8.5)
        # 分隔线
        pd = self.doc.add_paragraph()
        pd.paragraph_format.space_before = Pt(0)
        pd.paragraph_format.space_after = Pt(10)
        self._para_bottom_border(pd, self.accent.lstrip("#") or "1F4E79", 10)

    def build(self, html_text: str) -> Document:
        soup = BeautifulSoup(html_text or "", "lxml")
        style_css = "\n".join((s.string or s.get_text() or "") for s in soup.find_all("style"))
        if style_css:
            # 合并正文自带 CSS + 外部传入的原页 CSS
            rules2, vars2 = _parse_css(style_css)
            existing = {(r["spec"], tuple(str(t) for t in r["tokens"])) for r in self.css_rules}
            self.css_rules = rules2 + self.css_rules
            self.css_vars.update(vars2)
        self.set_body_css(soup)

        # 选取正文根节点：尽量取文字最多的 <article>，否则 body
        root = None
        articles = soup.find_all("article")
        if articles:
            best = max(articles, key=lambda a: len(a.get_text(" ", strip=True)))
            best_len = len(best.get_text(" ", strip=True))
            wrapper = soup.select_one("article.hv-rich-body")
            if wrapper is not None and len(wrapper.get_text(" ", strip=True)) > best_len * 1.02:
                root = wrapper
            else:
                root = best
        if root is None:
            root = soup.body or soup
        # 去掉标题重复
        for t in root.find_all(["h1"]):
            if self._is_title_duplicate(t):
                try:
                    t.decompose()
                except Exception:
                    pass
        self.add_title_block()
        body = self.doc
        # 若正文仍包含 html/body 包装，先展开
        def _unwrap(n, depth=0):
            if depth > 8:
                return n
            kids = [c for c in n.children if isinstance(c, Tag)]
            text_here = "".join(str(s).strip() for s in n.find_all(string=True, recursive=False))
            if len(kids) == 1 and kids[0].name.lower() in ("html", "body", "article") and not text_here:
                return _unwrap(kids[0], depth + 1)
            return n
        root = _unwrap(root)
        self._render_children(body, root, self.base_style)
        # 如果正文完全没有图片但有下载好的页面配图，作为「页面配图」附在文末
        body_imgs = len(root.find_all("img")) if isinstance(root, Tag) else 0
        if body_imgs == 0 and self.gallery_paths:
            self._add_gallery_images(body)
        # 文末分割线 + 归档说明
        try:
            endp = self.doc.add_paragraph()
            endp.paragraph_format.space_before = Pt(14)
            endp.paragraph_format.space_after = Pt(2)
            self._para_bottom_border(endp, "E5E7EB", 4)
            note = self.doc.add_paragraph()
            note.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            nr = note.add_run("HotVault 本地归档 · 内容按原页面富文本版式导出")
            nr.font.size = Pt(7.5)
            nr.font.color.rgb = RGBColor(0x9C, 0xA3, 0xAF)
        except Exception:
            pass
        return self.doc


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def write_docx_from_html(
    html_text: str,
    out_path: str | Path,
    *,
    title: str,
    source_name: str = "",
    source_url: str = "",
    published_at: str = "",
    fetched_at: str = "",
    author: str = "",
    site_label: str = "",
    image_map: dict[str, Path] | None = None,
    gallery_paths: list[Path] | None = None,
    extra_css: str = "",
    translated: bool = False,
    cache_dir: Path | None = None,
) -> dict:
    """把正文 HTML 写成 Word 文档，返回统计信息。出错时抛异常由调用方降级。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    builder = DocxBuilder(
        title=title, source_name=source_name, source_url=source_url,
        published_at=published_at, fetched_at=fetched_at, author=author,
        site_label=site_label, image_map=image_map, gallery_paths=gallery_paths,
        extra_css=extra_css, translated=translated, cache_dir=cache_dir, referer=source_url,
    )
    doc = builder.build(html_text)
    doc.save(str(out_path))
    stats = dict(builder.stats)
    stats.update({"ok": True, "path": str(out_path), "size": out_path.stat().st_size})
    return stats


def simple_html_from_markdown(title: str, md_text: str, url: str = "") -> str:
    """没有 正文.html 时的兜底：把 Markdown 标题/段落/列表/引用转成简单 HTML。"""
    import html as _html
    parts: list[str] = []
    in_code = False
    for line in (md_text or "").splitlines():
        s = line.rstrip()
        if s.strip().startswith(("```", "~~~")):
            in_code = not in_code
            parts.append("<pre><code>" if in_code else "</code></pre>")
            continue
        if in_code:
            parts.append(_html.escape(s))
            continue
        st = s.strip()
        if not st:
            continue
        if st.startswith("###### "):
            parts.append(f"<h6>{_html.escape(st[7:])}</h6>")
        elif st.startswith("##### "):
            parts.append(f"<h5>{_html.escape(st[6:])}</h5>")
        elif st.startswith("#### "):
            parts.append(f"<h4>{_html.escape(st[5:])}</h4>")
        elif st.startswith("### "):
            parts.append(f"<h3>{_html.escape(st[4:])}</h3>")
        elif st.startswith("## "):
            parts.append(f"<h2>{_html.escape(st[3:])}</h2>")
        elif st.startswith("# "):
            parts.append(f"<h1>{_html.escape(st[2:])}</h1>")
        elif st.startswith("> "):
            parts.append(f"<blockquote>{_html.escape(st[2:])}</blockquote>")
        elif re.match(r"^[-*+]\s+", st):
            parts.append(f"<p>• {_html.escape(st[2:])}</p>")
        elif re.match(r"^\d+[.)]\s+", st):
            parts.append(f"<p>{_html.escape(st)}</p>")
        else:
            # 保留 **bold** / *italic* 的简单行内标记
            esc = _html.escape(st)
            esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
            esc = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", esc)
            parts.append(f"<p>{esc}</p>")
    body = "\n".join(parts) or f"<p>{_html.escape(title)}</p>"
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{_html.escape(title)}</title></head><body><article>{body}</article></body></html>"
