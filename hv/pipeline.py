from __future__ import annotations

import copy
import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

from . import archiver, classifier, docx_writer, downloader, extractor, hot, llm, paths, scraper, site_profiles, store, translator

_TASK_LOCK = threading.RLock()
_TASKS: dict = {}
_CANCEL: set = set()
_EXECUTOR = ThreadPoolExecutor(max_workers=3, thread_name_prefix="hv-task")


class LowQualityPageError(RuntimeError):
    """Page has no meaningful main content (nav/footer shell, login wall or JS-only page)."""
    pass


def log_line(tid: str, msg: str) -> None:
    ts = store.now().strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t is not None:
            t.setdefault("logs", []).append(line)
            if len(t["logs"]) > 500:
                t["logs"] = t["logs"][-500:]
            t["updated_at"] = store.iso()
        save_tasks()
    try:
        print(f"[task {tid}] {msg}", flush=True)
    except Exception:
        pass


def save_tasks() -> None:
    with _TASK_LOCK:
        items = sorted(_TASKS.values(), key=lambda x: x.get("created_at", ""), reverse=True)[:100]
        try:
            store.write_json(paths.TASKS_FILE, items)
        except Exception:
            pass


def load_tasks() -> None:
    with _TASK_LOCK:
        data = store.read_json(paths.TASKS_FILE, [])
        if isinstance(data, list):
            for t in data:
                if not isinstance(t, dict) or not t.get("id"):
                    continue
                if t.get("status") in ("running", "queued"):
                    t["status"] = "interrupted"
                    t["stage"] = "上次运行被中断"
                _TASKS[t["id"]] = t


def new_task(type_: str, title: str, meta: dict | None = None) -> str:
    tid = uuid.uuid4().hex[:10]
    task = {
        "id": tid, "type": type_, "title": title, "status": "queued", "progress": 0,
        "stage": "排队中", "created_at": store.iso(), "started_at": "", "ended_at": "",
        "logs": [], "stats": {"topics": 0, "files": 0, "translated": 0, "failed": 0, "errors": 0},
        "topics": [], "meta": meta or {}, "error": "",
    }
    with _TASK_LOCK:
        _TASKS[tid] = task
        save_tasks()
    return tid


def submit_task(tid: str, fn) -> str:
    def runner():
        with _TASK_LOCK:
            t = _TASKS.get(tid)
            if t is None:
                return
            t["status"] = "running"
            t["started_at"] = store.iso()
            t["stage"] = "开始执行"
        save_tasks()
        try:
            fn(tid)
            with _TASK_LOCK:
                t = _TASKS.get(tid)
                if t and t["status"] == "running":
                    t["status"] = "done"
                    t["progress"] = 100
                    t["stage"] = "已完成"
                    t["ended_at"] = store.iso()
            save_tasks()
        except Exception as e:  # noqa: BLE001
            with _TASK_LOCK:
                t = _TASKS.get(tid)
                if t:
                    t["status"] = "failed"
                    t["error"] = f"{type(e).__name__}: {str(e)[:400]}"
                    t["stage"] = "失败"
                    t["ended_at"] = store.iso()
                    t.setdefault("logs", []).append(f"[{store.now().strftime('%H:%M:%S')}] 任务失败: {t['error']}")
            try:
                print(traceback.format_exc(), flush=True)
            except Exception:
                pass
            save_tasks()
    _EXECUTOR.submit(runner)
    return tid


def get_task(tid: str) -> dict | None:
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        return json.loads(json.dumps(t, ensure_ascii=False)) if t else None


def list_tasks(limit: int = 50) -> list:
    with _TASK_LOCK:
        items = sorted(_TASKS.values(), key=lambda x: (x.get("created_at", ""), x.get("id", "")), reverse=True)[:limit]
        return json.loads(json.dumps(items, ensure_ascii=False))


def cancel_task(tid: str) -> bool:
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if not t or t.get("status") not in ("queued", "running"):
            return False
        _CANCEL.add(tid)
        t["stage"] = "正在停止…"
        save_tasks()
    return True


def is_cancelled(tid: str) -> bool:
    return tid in _CANCEL


def clear_finished_tasks() -> int:
    removed = 0
    with _TASK_LOCK:
        for k in list(_TASKS.keys()):
            if _TASKS[k].get("status") in ("done", "failed", "cancelled", "interrupted"):
                del _TASKS[k]
                removed += 1
        save_tasks()
    return removed


# ---------------------------------------------------------------------------
#  filesystem helpers
# ---------------------------------------------------------------------------

def safe_folder(name: str, fallback: str = "未命名主题", max_len: int = 48) -> str:
    name = (name or "").strip()
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = fallback
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or fallback


PROGRAM_EXTS = {
    ".js", ".mjs", ".cjs", ".css", ".map", ".woff", ".woff2", ".ttf", ".ttc", ".otf", ".eot",
    ".wasm", ".webmanifest", ".gz", ".br", ".sha256", ".jsonl", ".ico",
}


def _is_program_artifact(path: Path, root: Path | None = None) -> bool:
    """True for web page runtime assets / ArchiveBox mirrored resources that drown the library."""
    if path.name.startswith("~$") or path.name.startswith("."):
        return True
    if path.suffix.lower() in PROGRAM_EXTS:
        return True
    if "_docx_img_cache" in {p.lower() for p in path.parts}:
        return True
    try:
        rel = path.relative_to(root) if root is not None else path
        return "archivebox" in {p.lower() for p in rel.parts[:-1]}
    except Exception:
        return "archivebox" in {p.lower() for p in path.parts[:-1]}


def _iter_visible_files(root: Path):
    if not root.exists():
        return
    for f in root.rglob("*"):
        if f.is_file() and not _is_program_artifact(f, root):
            yield f


def _prepare_topic_dirs(tdir: Path) -> None:
    for sub in ("原版/图片", "原版/附件", "翻译版/图片", "翻译版/附件"):
        (tdir / sub).mkdir(parents=True, exist_ok=True)


def _new_topic_dir(date_str: str, title: str, url: str) -> tuple[Path, bool]:
    base = paths.OUTPUT_DIR / date_str
    base.mkdir(parents=True, exist_ok=True)
    safe = safe_folder(title)
    candidate = base / safe
    n = 2
    while candidate.exists():
        meta_p = candidate / "meta.json"
        if meta_p.exists():
            try:
                old = json.loads(meta_p.read_text(encoding="utf-8"))
                if old.get("url") == url and url:
                    return candidate, False
            except Exception:
                pass
        candidate = base / f"{safe}_{n}"
        n += 1
        if n > 60:
            break
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate, True


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(paths.OUTPUT_DIR)).replace("\\", "/")
    except Exception:
        return str(p)


def _count_files(root: Path) -> int:
    if not root.exists():
        return 0
    return sum(1 for _ in _iter_visible_files(root))


def _rm_tree(p: Path) -> None:
    try:
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass


def _unique_dest(dest_dir: Path, filename: str) -> Path:
    p = dest_dir / filename
    if not p.exists():
        return p
    stem, suf = p.stem, p.suffix
    for i in range(1, 1000):
        q = dest_dir / f"{stem}_{i}{suf}"
        if not q.exists():
            return q
    return dest_dir / f"{stem}_{uuid.uuid4().hex[:4]}{suf}"


_DEFAULT_EXT = {"视频": ".mp4", "音频": ".mp3", "PDF": ".pdf", "Word": ".docx", "Excel": ".xlsx", "PPT": ".pptx", "字幕": ".srt", "图片": ".jpg", "文本": ".txt"}


def _download_one(url: str, dest_dir: Path, kind: str, referer: str, max_mb: int, timeout: int, overwrite: bool = False) -> dict:
    try:
        return downloader.download_attachment(url, dest_dir, kind, referer, max_mb, timeout, overwrite=overwrite)
    except Exception as e:  # noqa: BLE001
        return {"url": url, "name": extractor.url_filename(url, fallback="file"), "kind": kind, "ok": False,
                "error": f"{type(e).__name__}: {str(e)[:120]}", "engine": ""}


# ---------------------------------------------------------------------------
#  translation
# ---------------------------------------------------------------------------

def _collect_translation_items(tdir: Path, translate_html: bool = True, log=None) -> list:
    orig, trans = tdir / "原版", tdir / "翻译版"
    items: list[tuple[Path, Path]] = []
    md = orig / "正文.md"
    if md.exists():
        items.append((md, trans / "正文.md"))
    body_html = orig / "正文.html"
    if body_html.exists():
        items.append((body_html, trans / "正文.html"))
    html = orig / "网页.html"
    if html.exists() and translate_html:
        size_ok = html.stat().st_size <= 600_000
        visible_len = 0
        if size_ok:
            try:
                raw_html = html.read_text(encoding="utf-8", errors="replace")
                stripped = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw_html)
                visible_len = len(re.sub(r"<[^>]+>", " ", stripped))
            except Exception:
                visible_len = 0
        if size_ok and visible_len <= 12000:
            items.append((html, trans / "网页.html"))
        elif log:
            log("网页 HTML 过大或正文过长，跳过整页翻译（仅翻译正文与附件，完整原页见 原版/网页.html）")
    for sub in ("附件", "图片"):
        d = orig / sub
        if d.exists():
            for f in sorted(d.iterdir()):
                if f.is_file():
                    items.append((f, trans / sub / f.name))
    return items


def _strip_md(text: str) -> str:
    out = []
    in_fence = False
    for ln in text.splitlines():
        if ln.strip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if ln.startswith("> "):
            continue
        if re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$", ln):
            continue
        ln = re.sub(r"^#{1,6}\s*", "", ln)
        ln = re.sub(r"!\[([^\]]*)\]\([^)]+\)", lambda m: ("[图片] " + m.group(1)).strip(), ln)
        ln = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: f"{m.group(1)} ({m.group(2)})", ln)
        ln = re.sub(r"`([^`]*)`", r"\1", ln)
        ln = re.sub(r"<[^>]+>", "", ln)
        ln = re.sub(r"\*\*(.*?)\*\*|__(.*?)__", lambda m: m.group(1) or m.group(2) or "", ln)
        ln = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", ln)
        if "|" in ln:
            ln = " | ".join(p.strip() for p in ln.strip("|").split("|"))
        out.append(ln)
    return "\n".join(out).strip()


def _do_translation(tid: str, tdir: Path, log, progress_cb=None) -> list:
    settings = store.load_settings()
    translate_html = bool(settings["translate"].get("translate_html", True))
    items = _collect_translation_items(tdir, translate_html, log=log)
    results = []
    if not items:
        if log:
            log("没有需要翻译的文件")
        return results
    if not translator.engine_info().get("ok"):
        if log:
            log("离线翻译器未就绪（缺少 Argos 模型），跳过翻译")
        for src, dst in items:
            results.append({"src": _rel(src), "dst": _rel(dst), "status": "skipped", "note": "离线翻译器未就绪（缺少 Argos 模型）"})
        return results
    total = len(items)
    for i, (src, dst) in enumerate(items):
        if is_cancelled(tid):
            results.append({"src": _rel(src), "dst": _rel(dst), "status": "skipped", "note": "任务已取消"})
            continue
        if log:
            log(f"翻译 ({i + 1}/{total}) {src.name} → {dst.parent.name}/{dst.name}")
        res = translator.translate_file(src, dst.parent, dst.name)
        results.append({
            "src": _rel(src), "dst": _rel(dst), "status": res.get("status", "failed"),
            "note": res.get("note", ""), "error": res.get("error", ""), "elapsed": res.get("elapsed", 0),
            "tokens": res.get("tokens", 0),
            "ok": bool(res.get("ok")),
        })
        if log:
            if res.get("ok"):
                tail = f" · {res.get('note')}" if res.get("note") else ""
                log(f"   ↳ 完成 [{res.get('status')}] {res.get('elapsed', 0)}s{tail}")
            else:
                log(f"   ↳ 失败: {str(res.get('error', ''))[:180]}")
        if progress_cb:
            try:
                progress_cb(i + 1, total)
            except Exception:
                pass
    return results


def _summarize_translation(results: list) -> dict:
    total = len(results)
    ok = sum(1 for r in results if r.get("status") in ("translated", "copied", "partial") and r.get("ok", True))
    failed = sum(1 for r in results if r.get("status") == "failed")
    skipped = sum(1 for r in results if r.get("status") == "skipped")
    translated = sum(1 for r in results if r.get("status") == "translated")
    copied = sum(1 for r in results if r.get("status") == "copied")
    partial = sum(1 for r in results if r.get("status") == "partial")
    if total == 0 or (skipped == total):
        status = "skipped"
    elif failed == 0:
        status = "ok"
    elif ok == 0:
        status = "failed"
    else:
        status = "partial"
    return {"status": status, "total": total, "ok": ok, "translated": translated, "copied": copied,
            "partial": partial, "failed": failed, "skipped": skipped}


def _write_translation_report(tdir: Path, results: list) -> None:
    report = {"updated_at": store.iso(), "summary": _summarize_translation(results), "items": results}
    try:
        store.write_json(tdir / "翻译结果.json", report)
    except Exception:
        pass


def _extract_page_meta(raw_html: str) -> tuple[str, str, str, str]:
    """从原网页 HTML 提取作者、站点名、发布时间、原页内嵌 CSS（用于 Word 还原页面样式）。"""
    author = site_label = pub_time = ""
    extra_css = ""
    if not raw_html:
        return author, site_label, pub_time, extra_css
    try:
        m = re.search(r"""<meta[^>]+(?:name|property)\s*=\s*["'](?:author|article:author|og:article:author)["'][^>]+content\s*=\s*["']([^"']{1,80})["']""", raw_html, re.I)
        if m:
            author = m.group(1).strip()
        m = re.search(r"""<meta[^>]+(?:name|property)\s*=\s*["'](?:og:site_name|application-name)["'][^>]+content\s*=\s*["']([^"']{1,80})["']""", raw_html, re.I)
        if m:
            site_label = m.group(1).strip()
        m = re.search(r"""<meta[^>]+(?:property|name)\s*=\s*["'](?:article:published_time|datePublished|pubdate)["'][^>]+content\s*=\s*["']([^"']{4,40})["']""", raw_html, re.I)
        if m:
            pub_time = m.group(1).strip()
    except Exception:
        pass
    try:
        blocks = re.findall(r"<style[^>]*>(.*?)</style>", raw_html, re.I | re.S)
        css_parts = []
        total = 0
        for b in blocks:
            b = (b or "").strip()
            if not b or len(b) > 250_000:
                continue
            css_parts.append(b)
            total += len(b)
            if total > 320_000:
                break
        extra_css = "\n".join(css_parts)
    except Exception:
        extra_css = ""
    return author, site_label, pub_time, extra_css


def generate_topic_docx(tdir: Path, log=None, variants: tuple[str, ...] = ("原版", "翻译版"),
                        meta_override: dict | None = None) -> dict:
    """为主题生成 Word 版正文（原版/翻译版），并清理旧的 正文.txt。"""
    tdir = Path(tdir)
    meta = meta_override if isinstance(meta_override, dict) else (store.read_json(tdir / "meta.json", {}) or {})
    manifest = store.read_json(tdir / "下载清单.json", []) or []
    page_info = store.read_json(tdir / "原版" / "页面信息.json", {}) or {}
    title = str(meta.get("title") or meta.get("topic") or tdir.name)
    url = str(meta.get("url") or page_info.get("url") or "")
    source_name = str(meta.get("source") or "")
    published_at = str(page_info.get("published_at") or "")
    fetched_at = str(meta.get("crawled_at") or meta.get("updated_at") or "")
    raw_html = ""
    raw_path = tdir / "原版" / "网页.html"
    if raw_path.exists():
        try:
            if raw_path.stat().st_size <= 4_000_000:
                raw_html = raw_path.read_text(encoding="utf-8", errors="replace")
            else:
                with raw_path.open("r", encoding="utf-8", errors="replace") as fh:
                    raw_html = fh.read(1_500_000)
        except Exception:
            raw_html = ""
    author, site_label, meta_pub, extra_css = _extract_page_meta(raw_html)
    if not published_at and meta_pub:
        published_at = meta_pub

    out: dict = {}
    for variant in variants:
        folder = tdir / variant
        if not folder.exists():
            continue
        html_path = folder / "正文.html"
        md_path = folder / "正文.md"
        out_path = folder / "正文.docx"
        if variant == "翻译版":
            if not (html_path.exists() or md_path.exists()):
                continue
        elif not (html_path.exists() or md_path.exists()):
            continue
        try:
            if html_path.exists() and html_path.stat().st_size > 40:
                html_text = html_path.read_text(encoding="utf-8", errors="replace")
            else:
                md_text = md_path.read_text(encoding="utf-8", errors="replace") if md_path.exists() else ""
                html_text = docx_writer.simple_html_from_markdown(title, md_text, url)
            doc_title = title
            if variant == "翻译版" and md_path.exists():
                try:
                    for ln in md_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff").splitlines():
                        if ln.strip():
                            if ln.startswith("# "):
                                cand = ln[2:].strip()
                                if cand:
                                    doc_title = cand
                            break
                except Exception:
                    pass
            # 图片映射：按下载清单 URL→本地文件；翻译版优先用翻译版图片目录，找不到退回原版
            image_map: dict[str, Path] = {}
            gallery_paths: list[Path] = []
            variant_img_dir = folder / "图片"
            orig_img_dir = tdir / "原版" / "图片"
            for item in manifest:
                if not isinstance(item, dict):
                    continue
                nm = str(item.get("name") or "")
                if not nm:
                    continue
                p = None
                for base in (variant_img_dir, orig_img_dir):
                    cand = base / nm
                    if cand.exists():
                        p = cand
                        break
                if p is None:
                    continue
                u = str(item.get("url") or "")
                if u:
                    image_map[u] = p
                    image_map[u.split("?")[0]] = p
                if item.get("kind") == "图片":
                    gallery_paths.append(p)
            # 没有下载清单时，也把图片目录里的文件纳入图库
            if not gallery_paths and variant_img_dir.exists():
                gallery_paths = [f for f in sorted(variant_img_dir.iterdir()) if f.is_file() and f.suffix.lower() not in (".json",)]
            target_docx = out_path
            try:
                res = docx_writer.write_docx_from_html(
                    html_text, target_docx,
                    title=doc_title, source_name=source_name, source_url=url,
                    published_at=published_at, fetched_at=fetched_at,
                    author=author, site_label=site_label,
                    image_map=image_map, gallery_paths=gallery_paths,
                    extra_css=extra_css, translated=(variant == "翻译版"),
                    cache_dir=folder / "_docx_img_cache",
                )
            except PermissionError:
                # 用户正在用 Word/WPS 打开正文.docx 时无法覆盖，改存为 正文_新版.docx 不丢内容
                alt = folder / "正文_新版.docx"
                res = docx_writer.write_docx_from_html(
                    html_text, alt,
                    title=doc_title, source_name=source_name, source_url=url,
                    published_at=published_at, fetched_at=fetched_at,
                    author=author, site_label=site_label,
                    image_map=image_map, gallery_paths=gallery_paths,
                    extra_css=extra_css, translated=(variant == "翻译版"),
                    cache_dir=folder / "_docx_img_cache",
                )
                res["locked_fallback"] = True
                if log:
                    log(f"正文.docx 正被 Word/WPS 占用，{variant}已另存为 正文_新版.docx")
            out[variant] = res
            if log:
                log(f"生成 Word 文档（{variant}）：正文.docx · {res.get('paragraphs', 0)} 段 · "
                    f"{res.get('images', 0)} 张图 · {res.get('tables', 0)} 个表格 · {int(res.get('size', 0)) // 1024} KB")
        except Exception as e:  # noqa: BLE001
            out[variant] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            if log:
                log(f"生成 Word 文档失败（{variant}）: {type(e).__name__}: {str(e)[:160]}")
    # 清理旧的纯文本正文（用户要求不要 txt，统一用 Word）；旧 txt 不永久删除，隔离归档到 data/archivebox/txt_quarantine
    for variant in ("原版", "翻译版"):
        f = tdir / variant / "正文.txt"
        ok = isinstance(out.get(variant), dict) and out[variant].get("ok")
        if f.exists() and ok:
            try:
                try:
                    rel = tdir.resolve().relative_to(paths.OUTPUT_DIR.resolve())
                except Exception:
                    rel = Path(tdir.name)
                dest = paths.DATA_DIR / "archivebox" / "txt_quarantine" / rel / variant / "正文.txt"
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    dest = dest.with_name(f"正文_{int(time.time())}.txt")
                shutil.move(str(f), str(dest))
            except Exception:
                pass
    # 更新 meta 文件计数
    try:
        mp = tdir / "meta.json"
        if mp.exists():
            m = store.read_json(mp, {}) or {}
            files = {"original": _count_files(tdir / "原版"), "translated": _count_files(tdir / "翻译版")}
            m["files"] = files
            m["has_translated"] = files["translated"] > 0
            m["word_documents"] = {k: str(Path(v["path"]).name) if isinstance(v, dict) and v.get("ok") else "" for k, v in out.items()}
            store.write_json(mp, m)
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
#  one topic pipeline
# ---------------------------------------------------------------------------

def crawl_topic(tid: str, url: str, title_hint: str = "", source_name: str = "", source_type: str = "site",
                options: dict | None = None, date_str: str | None = None, stats: dict | None = None) -> dict:
    settings = store.load_settings()
    opts = {
        "translate": True, "attachments": True,
        "archivebox": bool(settings["crawl"].get("use_archivebox", False)),
        "mode": settings["crawl"].get("default_mode", "auto"),
        "category_hint": "",
        "max_images": int(settings["crawl"].get("max_images", 12)),
        "max_attachment_mb": int(settings["crawl"].get("max_attachment_mb", 80)),
        "timeout": int(settings["crawl"].get("request_timeout", 25)),
        "skip_low_quality": False,
    }
    opts.update(options or {})
    date_str = date_str or store.today_str()
    log = lambda m: log_line(tid, m)  # noqa: E731
    log(f"抓取页面: {url}")
    pre = opts.get("prefetched_item") or {}
    pre_pack = pre.get("prefetched") if isinstance(pre.get("prefetched"), dict) else None
    pre_parsed = pre_pack.get("parsed") if pre_pack else None
    feed_fb = pre.get("feed_fallback") if isinstance(pre.get("feed_fallback"), dict) else None
    fallback = False
    if pre_parsed:
        parsed = copy.deepcopy(pre_parsed)
        final_url = pre.get("url") or url
        page = {
            "ok": True, "status": 200, "url": final_url,
            "html": pre_pack.get("html") or parsed.get("main_html") or "",
            "mode_used": pre_pack.get("mode_used") or "profile", "elapsed": 0,
        }
        log(f"使用站点专属解析数据（{page.get('mode_used')}），无需再次抓取页面")
    else:
        msn_res = None
        if "msn.com" in ((urlparse(url).hostname or "").lower()):
            msn_res = site_profiles.fetch_msn_article(url, timeout=opts["timeout"])
        if msn_res:
            parsed, msn_doc = msn_res
            final_url = url
            page = {"ok": True, "status": 200, "url": final_url, "html": msn_doc,
                    "mode_used": "msn-api", "elapsed": 0}
            log("MSN 页面为 JavaScript 空壳，已通过 MSN 官方内容接口提取完整正文与配图")
        else:
            page = scraper.fetch_page(url, mode=opts["mode"], timeout=opts["timeout"])
            if not page["ok"]:
                err = page.get("error", "")[:120]
                if feed_fb:
                    parsed = copy.deepcopy(feed_fb)
                    final_url = url
                    page = {"ok": True, "status": 200, "url": final_url, "html": parsed.get("main_html") or "",
                            "mode_used": "feed-fallback", "elapsed": 0, "error": err}
                    log(f"页面抓取失败（{err}），改用专属来源摘要（标题、摘要、发布时间与配图）")
                elif source_type == "hot":
                    fallback = True
                    log(f"页面抓取失败（{err}），改为保存热点条目信息")
                else:
                    raise RuntimeError(f"页面抓取失败: {page.get('error', '')[:200]}")
            else:
                final_url = page.get("url") or url
                parsed = extractor.parse_page(page.get("html", ""), final_url)
                quality_probe = parsed.get("quality") or {}
                if opts.get("skip_low_quality") and quality_probe.get("level", "ok") in ("low", "summary"):
                    if feed_fb:
                        parsed = copy.deepcopy(feed_fb)
                        final_url = url
                        page = {**page, "html": parsed.get("main_html") or "",
                                "mode_used": (page.get("mode_used") or "") + "+feed-fallback"}
                        log(f"页面正文低质（{quality_probe.get('reason') or quality_probe.get('level')}），改用来源摘要或榜单条目兜底（不保存空壳页）")
                    else:
                        reason = quality_probe.get("reason") or "未抽取到有效正文"
                        raise LowQualityPageError(f"{reason}（{final_url}）")
    if fallback:
        final_url = page.get("url") or url
        parsed = {
            "title": title_hint, "description": "", "published_at": "", "main_text": "",
            "main_md": "", "main_html": "", "clean_html": "", "links": [], "attachments": [], "images": [],
            "quality": {"level": "fallback", "reason": "页面抓取失败，仅保留热点条目信息"},
        }
    quality = parsed.get("quality") or {}
    # ---- browser-sniffed media (handles JS players / blob-only / signed HLS URLs) ----
    if not fallback:
        media = list(page.get("media") or [])
        if opts["attachments"] and not media and not any(a.get("kind") in ("视频", "音频") for a in parsed.get("attachments", [])):
            html_low = (page.get("html") or "").lower()
            if any(tok in html_low for tok in (".m3u8", ".mpd", "<video", "<audio", "og:video", "player")) or extractor.is_video_page(final_url):
                try:
                    media = scraper.sniff_media(final_url, timeout=opts["timeout"]) or []
                except Exception as e:  # noqa: BLE001
                    log(f"媒体嗅探跳过: {str(e)[:100]}")
                    media = []
                if media:
                    log(f"浏览器媒体嗅探发现 {len(media)} 个音视频地址")
        if media:
            seen_media = {a.get("url") for a in parsed.get("attachments", [])}
            for m in media:
                u = m.get("url") if isinstance(m, dict) else str(m)
                if not u or u in seen_media or not u.startswith(("http://", "https://")):
                    continue
                kind_m = (m.get("kind") if isinstance(m, dict) else "") or extractor.kind_of(u) or "视频"
                parsed.setdefault("attachments", []).append({"url": u, "kind": kind_m, "text": "媒体嗅探"})
                seen_media.add(u)
    title = (title_hint or parsed.get("title") or final_url).strip()
    tdir, created = _new_topic_dir(date_str, title, url)
    _prepare_topic_dirs(tdir)
    orig, trans = tdir / "原版", tdir / "翻译版"
    log(f"主题目录: {date_str}/{tdir.name}/ {'（新建）' if created else '（复用）'}")
    now = store.iso()

    # ---- save original page & text ----
    if fallback:
        info_md = f"# {title}\n\n- 来源热点：{source_name}\n- 链接：{url}\n- 抓取时间：{now}\n\n> 原页面抓取失败，仅保留热点条目信息。\n"
        (orig / "热点信息.md").write_text(info_md, encoding="utf-8")
        (orig / "正文.md").write_text(info_md, encoding="utf-8")
        html_doc = f"<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\"><title>{title}</title></head><body>{info_md.replace(chr(10), '<br>')}</body></html>"
        (orig / "网页.html").write_text(html_doc, encoding="utf-8")
        (orig / "正文.html").write_text(html_doc, encoding="utf-8")
        main_text = info_md
    else:
        (orig / "网页.html").write_text(page.get("html", ""), encoding="utf-8")
        raw_text = parsed.get("main_text") or parsed.get("description") or ""
        if len(raw_text) > 8000:
            main_text = raw_text[:8000].rstrip() + "\n\n（正文过长，已截断为前 8000 字，完整内容见 原版/网页.html）"
        else:
            main_text = raw_text
        rich_md = (parsed.get("main_md") or "").strip() or main_text
        if len(rich_md) > 8000:
            rich_md = rich_md[:8000].rstrip() + "\n\n> （正文过长，已截断为前 8000 字，完整内容见 原版/网页.html）"
        md = f"# {title}\n\n> 来源：{final_url}\n> 抓取时间：{now}\n"
        if parsed.get("published_at"):
            md += f"> 发布时间：{parsed['published_at']}\n"
        md += f"\n{rich_md}\n"
        (orig / "正文.md").write_text(md, encoding="utf-8")
        body_html = parsed.get("main_html") or ""
        if body_html.strip():
            (orig / "正文.html").write_text(body_html, encoding="utf-8")
        store.write_json(orig / "页面信息.json", {
            "title": parsed.get("title") or title, "url": final_url, "requested_url": url,
            "status": page.get("status"), "mode_used": page.get("mode_used"),
            "fetched_at": now, "description": parsed.get("description", ""),
            "published_at": parsed.get("published_at", ""), "source": source_name,
            "quality": parsed.get("quality") or {},
        })

    # ---- download attachments & images ----
    manifest = []
    if opts["attachments"] and not fallback:
        _final_host = (urlparse(final_url).hostname or "").lower()
        if _final_host == "store.steampowered.com" or _final_host.endswith(".steampowered.com"):
            _atts = list(parsed.get("attachments") or [])
            _page_videos = [a for a in _atts if a.get("kind") == "视频"]
            if _page_videos:
                _m = re.search(r"/app/(\d+)", urlparse(final_url).path or "")
                _trailers = site_profiles.fetch_steam_trailers(_m.group(1), limit=2, timeout=opts["timeout"]) if _m else []
                _non_videos = [a for a in _atts if a.get("kind") != "视频"]
                if _trailers:
                    parsed["attachments"] = _non_videos + _trailers
                    log(f"Steam 商店页改用官方预告片 {len(_trailers)} 个（页面上的 {len(_page_videos)} 个视频是无声预览/动效，已跳过）")
                else:
                    parsed["attachments"] = _non_videos
                    log(f"Steam 页面视频多为无声预览/动效，已跳过 {len(_page_videos)} 个")
        todo = []
        seen = set()
        for a in parsed.get("attachments", []):
            u = a.get("url", "")
            if not u or u in seen:
                continue
            seen.add(u)
            todo.append((u, a.get("kind") or extractor.kind_of(u) or "文件", "附件"))
        imgs = parsed.get("images", [])[: opts["max_images"]]
        for u in imgs:
            if not u or u in seen:
                continue
            seen.add(u)
            todo.append((u, "图片", "图片"))
        if todo:
            log(f"发现附件/图片 {len(todo)} 个，开始下载…")
            def _dl(item):
                u, kind, folder = item
                dest_dir = orig / ("图片" if folder == "图片" else "附件")
                return _download_one(u, dest_dir, kind, final_url, opts["max_attachment_mb"], max(15, opts["timeout"]), overwrite=not created)
            with ThreadPoolExecutor(max_workers=4) as ex:
                for r in ex.map(_dl, todo):
                    if r.get("ok"):
                        rel = _rel((orig / ("图片" if r["kind"] == "图片" else "附件")) / r["name"])
                        item = {"url": r["url"], "kind": r["kind"], "name": r["name"], "path": rel, "size": r["size"], "status": "downloaded"}
                        if r.get("engine"):
                            item["engine"] = r["engine"]
                        manifest.append(item)
                    elif r.get("skipped"):
                        manifest.append({"url": r["url"], "kind": r["kind"], "name": r.get("name", ""), "size": 0, "status": "skipped", "reason": r.get("error", "")})
                    else:
                        manifest.append({"url": r["url"], "kind": r["kind"], "name": r.get("name", ""), "size": 0, "status": "failed", "error": r.get("error", "")})
            ok_n = sum(1 for m in manifest if m["status"] == "downloaded")
            skip_n = sum(1 for m in manifest if m["status"] == "skipped")
            bad_n = sum(1 for m in manifest if m["status"] == "failed")
            extra = f"，跳过 {skip_n} 个（如无声视频）" if skip_n else ""
            log(f"附件下载完成：成功 {ok_n} 个{extra}，失败 {bad_n} 个")
            if stats is not None:
                stats["files"] = stats.get("files", 0) + ok_n
    elif fallback:
        pass
    if manifest:
        store.write_json(orig / "下载清单.json", manifest)

    # ---- ArchiveBox snapshot (outside output/, so mirrored JS/CSS/fonts never pollute the library) ----
    abx_info = {"ok": False, "skipped": True}
    if opts["archivebox"] and settings["crawl"].get("use_archivebox", False) and not fallback:
        try:
            snap_dir = paths.ARCHIVEBOX_DIR / "topic_snapshots" / date_str / tdir.name / "ArchiveBox"
            abx_info = archiver.take_snapshot(final_url if final_url.startswith("http") else url, snap_dir, timeout=75, log=log)
            abx_info["skipped"] = False
            abx_info["location"] = str(snap_dir.relative_to(paths.ROOT)).replace("\\", "/")
        except Exception as e:  # noqa: BLE001
            log(f"ArchiveBox 快照失败（不影响主流程）: {str(e)[:120]}")
            abx_info = {"ok": False, "skipped": False, "error": str(e)[:200]}

    # ---- translation ----
    results = []
    if opts["translate"] and settings["translate"].get("enabled", True):
        if not translator.engine_info().get("ok"):
            log("离线翻译器未就绪（缺少 Argos 模型），跳过自动翻译；可运行 scripts\\install_argos_models.py 安装语言包")
        else:
            log("开始离线翻译到简体中文（Argos 本地翻译器，保留原格式）…")
            results = _do_translation(tid, tdir, log)
        _write_translation_report(tdir, results)
    elif opts["translate"]:
        log("翻译功能已在系统设置中关闭")

    # ---- Word 文档（原版 + 翻译版）：不再输出 正文.txt ----
    try:
        generate_topic_docx(tdir, log=log, meta_override={
            "title": title, "url": final_url, "source": source_name,
            "crawled_at": now, "updated_at": now,
        })
    except Exception as e:  # noqa: BLE001
        log(f"生成 Word 文档失败（不影响采集）: {type(e).__name__}: {str(e)[:160]}")

    # ---- classification ----
    try:
        cls = classifier.classify(title, main_text, final_url, source_name, opts.get("category_hint", ""))
    except Exception as e:  # noqa: BLE001
        log(f"分类失败，降级为「其他」: {str(e)[:120]}")
        cls = {"category": "其他", "tags": [], "summary": (main_text or "")[:140], "score": 0.3, "reason": "分类异常", "by": "fallback"}
    log(f"自动分类：{cls['category']}" + (f" · 标签: {'、'.join(cls['tags'][:4])}" if cls.get("tags") else ""))

    # ---- meta ----
    old_meta = {}
    if (tdir / "meta.json").exists():
        try:
            old_meta = json.loads((tdir / "meta.json").read_text(encoding="utf-8"))
        except Exception:
            pass
    files_orig = _count_files(orig)
    files_trans = _count_files(trans)
    summary_tr = _summarize_translation(results) if results else old_meta.get("translation", {"status": "skipped", "total": 0, "ok": 0, "failed": 0})
    meta = {
        "id": tdir.name, "date": date_str, "topic": tdir.name, "title": title, "url": final_url,
        "requested_url": url, "source": source_name, "source_type": source_type,
        "crawled_at": old_meta.get("crawled_at") or now, "updated_at": now,
        "category": cls["category"], "tags": cls.get("tags", []), "summary": cls.get("summary", ""),
        "score": cls.get("score", 0.5), "classification": {"by": cls.get("by"), "reason": cls.get("reason", "")},
        "quality": quality,
        "word_count": len(re.sub(r"\s+", "", main_text or "")),
        "files": {"original": files_orig, "translated": files_trans},
        "attachments": manifest,
        "archivebox": abx_info,
        "translation": summary_tr,
        "has_original": True, "has_translated": files_trans > 0,
    }
    store.write_json(tdir / "meta.json", meta)
    return meta


# ---------------------------------------------------------------------------
#  site tasks
# ---------------------------------------------------------------------------

_MULTI_PART_SUFFIXES = {
    "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn",
    "co.uk", "org.uk", "ac.uk", "gov.uk",
    "co.jp", "ne.jp", "or.jp", "ac.jp",
    "com.hk", "com.tw", "com.au", "net.au", "org.au", "com.sg", "com.br",
    "co.kr", "or.kr", "co.in", "com.mx", "com.tr", "com.ar", "co.nz", "co.za",
    "com.my", "com.ph", "com.vn", "com.pk", "co.id",
}
_BAD_SUBDOMAIN_PREFIXES = (
    "consent.", "accounts.", "account.", "auth.", "login.", "signin.", "oauth.",
    "static.", "cdn.", "assets.", "img.", "images.", "media.", "analytics.", "tracking.",
    "ads.", "adservice.", "doubleclick.", "pixel.", "metrics.",
)
_LOW_VALUE_PATH_RE = re.compile(
    r"/(?:login|logout|signin|sign-in|signup|sign-up|register|account|accounts|settings|preferences|"
    r"password|reset|forgot|contact(?:[-_/]?us)?|about(?:[-_/]?us)?|privacy(?:[-_]?policy)?|"
    r"terms(?:[-_]?of[-_]?(?:service|use))?|tos|cookie(?:s|-policy)?|legal|imprint|careers?|jobs?|"
    r"press|newsletter|subscribe|advertise|advertising|developers?|creators?|howyoutubeworks|new|labs|"
    r"policy|safety|guidelines|community(?:[-_]?guidelines)?|help|support|faq|download|app|"
    r"tag|tags|category|categories|search|user|users|member|members|author|authors)(?:/|$|\.)",
    re.I,
)


def _host_of(url_or_host: str) -> str:
    s = (url_or_host or "").strip()
    if not s:
        return ""
    if "://" in s:
        try:
            return (urlparse(s).hostname or "").lower().strip(".")
        except Exception:
            return ""
    h = s.split("/")[0].strip()
    if h.startswith("["):
        h = h.split("]")[0].strip("[")
    elif h.count(":") == 1:
        h = h.split(":")[0]
    return h.lower().strip(".")


def _site_root_domain(host: str) -> str:
    host = _host_of(host)
    if not host or host == "localhost" or ":" in host or re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", host):
        return host
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _MULTI_PART_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _host_in_site_scope(host: str, base_host: str, include_subdomains: bool = True) -> bool:
    host, base = _host_of(host), _host_of(base_host)
    if not host or not base:
        return False
    if host == base:
        return True
    if not include_subdomains:
        return False
    root = _site_root_domain(base)
    if root == base and (base == "localhost" or re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", base) or ":" in base):
        return False
    return host == root or host.endswith("." + root)


def _url_dedupe_key(u: str) -> str:
    try:
        p = urlparse(u)
        host = _host_of(p.netloc)
        if host.startswith("www."):
            host = host[4:]
        q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith(("utm_", "fbclid", "gclid", "igshid", "msclkid"))]
        return urlunparse((p.scheme.lower(), host, (p.path or "/").rstrip("/") or "/", "", urlencode(sorted(q)), ""))
    except Exception:
        return u


def _subdomain_hosts(parsed_links: list, base_url: str) -> list:
    base_host = _host_of(base_url)
    found = set()
    for l in parsed_links or []:
        h = _host_of((l or {}).get("url", ""))
        if not h or h == base_host:
            continue
        if not _host_in_site_scope(h, base_host, True):
            continue
        if h.startswith(_BAD_SUBDOMAIN_PREFIXES):
            continue
        found.add(h)
    return sorted(found)


def _probe_common_subdomains(base_url: str, known_hosts: set | None = None, timeout: int = 5) -> list:
    """Lightweight discovery for common content subdomains when homepage exposes none."""
    base_host = _host_of(base_url)
    root = _site_root_domain(base_host)
    if not root or root == "localhost" or ":" in root or re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", root):
        return []
    if root == base_host and "." not in root:
        return []
    known = set(known_hosts or []) | {base_host}
    candidates = []
    for sub in ("www", "m", "blog", "news", "docs", "en"):
        h = f"{sub}.{root}"
        if h not in known:
            candidates.append(h)
    if not candidates:
        return []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

    def _check(host: str):
        for scheme in ("https", "http"):
            try:
                r = requests.get(f"{scheme}://{host}/", timeout=max(2, int(timeout)), allow_redirects=True, stream=True, headers=headers)
                final_host = _host_of(r.url)
                status = int(getattr(r, "status_code", 0) or 0)
                try:
                    r.close()
                except Exception:
                    pass
                if 200 <= status < 400 and final_host in known:
                    continue
                if 200 <= status < 400 and final_host and _host_in_site_scope(final_host, base_host, True) and not final_host.startswith(_BAD_SUBDOMAIN_PREFIXES):
                    # 只接受最终落到子域名（而不是跳回主站）的地址
                    if final_host != base_host:
                        return r.url
            except Exception:
                continue
        return None

    hits = []
    try:
        with ThreadPoolExecutor(max_workers=4) as ex:
            for res in ex.map(_check, candidates[:6]):
                if res and res not in hits:
                    hits.append(res)
    except Exception:
        return hits
    return hits[:3]


def _pick_site_links(parsed_links: list, base_url: str, max_extra: int, include_subdomains: bool = True) -> list:
    base_host = _host_of(base_url)
    base_path = (urlparse(base_url).path or "/").rstrip("/") or "/"
    scored = []
    seen = set()
    for l in parsed_links:
        u = (l or {}).get("url", "")
        if not u:
            continue
        p = urlparse(u)
        if p.scheme not in ("http", "https"):
            continue
        host = _host_of(p.netloc)
        if not _host_in_site_scope(host, base_host, include_subdomains):
            continue
        is_sub = host != base_host
        if is_sub and host.startswith(_BAD_SUBDOMAIN_PREFIXES):
            continue
        path = p.path or "/"
        low = path.lower()
        if any(low.endswith(ext) for ext in extractor.EXT_KINDS.keys()):
            continue
        if _LOW_VALUE_PATH_RE.search(low):
            continue
        norm_path = low.rstrip("/") or "/"
        if norm_path in ("/", ""):
            continue
        if not is_sub and norm_path == base_path.lower():
            continue
        key = _url_dedupe_key(u)
        if key in seen:
            continue
        score = 0
        if re.search(r"/(article|news|post|p/|detail|a/|doc|content|story|read|watch|video|shorts)", low):
            score += 3
        if re.search(r"\d{4,}|/\d{4}[-/]\d{2}", low):
            score += 2
        if len((l or {}).get("text", "") or "") >= 12:
            score += 2
        if len([x for x in low.split("/") if x]) > 5:
            score -= 2
        if low.endswith((".html", ".htm", ".shtml")):
            score += 1
        if is_sub:
            score += 1  # 子域名内容页与主站内容页一起纳入候选
        seen.add(key)
        scored.append((score, u, host))
    scored.sort(key=lambda x: (-x[0], x[1]))
    limit = max(0, max_extra)
    if not include_subdomains:
        return [u for _, u, _ in scored[:limit]]
    # 主站与子域名混抓：子域名最多占一半名额，且只要发现子域名内容页就至少保留 1 个
    sub_cap = max(1, limit // 2)
    picked, sub_count = [], 0
    for _, u, host in scored:
        if host != base_host:
            if sub_count >= sub_cap:
                continue
            sub_count += 1
        picked.append(u)
        if len(picked) >= limit:
            break
    if limit >= 1 and picked and sub_count == 0:
        sub_cands = [x for x in scored if x[2] != base_host and x[1] not in picked]
        if sub_cands:
            picked[-1] = sub_cands[0][1]
    if len(picked) < limit:  # 主站候选不足时，用剩余子域名候选补满名额
        for _, u, _ in scored:
            if u not in picked:
                picked.append(u)
            if len(picked) >= limit:
                break
    return picked[:limit]


def run_sites_task(tid: str, site_ids: list, count: int | None = None) -> None:
    log = lambda m: log_line(tid, m)  # noqa: E731
    settings = store.load_settings()
    sites = store.load_sites()
    by_id = {s["id"]: s for s in sites}
    chosen = [by_id[i] for i in site_ids if i in by_id]
    limit = int(count or settings["crawl"].get("max_sites_per_run", 3))
    chosen = chosen[: max(1, limit)]
    if not chosen:
        raise RuntimeError("没有可抓取的站点")
    log(f"本次抓取网站数量：{len(chosen)}（{'、'.join(s['name'] for s in chosen)}）")
    total_topics = 0
    failed = 0
    skipped = 0
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t:
            t["meta"] = {"site_ids": [s["id"] for s in chosen], "count": len(chosen)}
    n_sites = len(chosen)
    for si, site in enumerate(chosen):
        if is_cancelled(tid):
            break
        log(f"===== 站点 {si + 1}/{n_sites}: {site['name']} ({site['url']}) =====")
        status = "done"
        site_topics = 0
        site_failed = 0
        site_skipped = 0
        try:
            timeout = int(settings["crawl"].get("request_timeout", 25))
            include_subdomains = bool(site.get("include_subdomains", True))
            max_pages = max(1, int(site.get("max_pages") or settings["crawl"].get("default_max_pages", 4)))
            profile = site_profiles.profile_for_url(site["url"])
            items: list[dict] = []
            if profile:
                log(f"站点专属解析：{profile['label']} —— {profile['strategy']}")
                items = site_profiles.discover(
                    site, max_pages=max_pages, include_subdomains=include_subdomains,
                    timeout=timeout, log=log,
                )
            plan: list[dict] = []
            if items:
                plan = [it for it in items if isinstance(it, dict) and it.get("url")][:max_pages]
            else:
                if profile:
                    log("专属解析没有返回可用条目，回退到通用首页链接发现")
                mode0 = site_profiles.effective_mode(site, profile)
                page = scraper.fetch_page(site["url"], mode=mode0, timeout=timeout)
                if not page["ok"]:
                    raise RuntimeError(page.get("error") or "首页抓取失败")
                home_url = page.get("url") or site["url"]
                parsed = extractor.parse_page(page.get("html", ""), home_url)
                log("同时抓取子域名：开启（同一主域名下的子域名页面会自动纳入）" if include_subdomains else "同时抓取子域名：关闭（只抓取当前站点主机页面）")
                urls = [home_url]
                base_host = _host_of(home_url)
                page_links = parsed.get("links", [])
                for u in _pick_site_links(page_links, home_url, max_pages - 1, include_subdomains=include_subdomains):
                    if _url_dedupe_key(u) not in {_url_dedupe_key(x) for x in urls}:
                        urls.append(u)
                sub_hosts = _subdomain_hosts(page_links, home_url) if include_subdomains else []
                if sub_hosts:
                    log(f"首页发现子域名链接：{'、'.join(sub_hosts[:8])}{' 等' if len(sub_hosts) > 8 else ''}")
                selected_subs = {_host_of(u) for u in urls[1:]} - {base_host}
                if include_subdomains and max_pages > 1 and not selected_subs:
                    probed = _probe_common_subdomains(
                        home_url, known_hosts={base_host} | set(sub_hosts), timeout=min(5, max(2, timeout)),
                    )
                    for pu in probed:
                        if _url_dedupe_key(pu) in {_url_dedupe_key(x) for x in urls}:
                            continue
                        if len(urls) < max_pages:
                            urls.append(pu)
                        elif len(urls) >= 2:
                            urls[-1] = pu
                        log(f"子域名探测发现：{_host_of(pu)} → {pu}")
                plan = [{"url": u, "title_hint": "", "mode": mode0} for u in urls]
                plan_subs = sorted({_host_of(u) for u in urls} - {base_host})
                log(f"计划抓取 {len(plan)} 个页面（站点抓取数量上限 {max_pages}" +
                    (f"；含子域名：{'、'.join(plan_subs)}" if plan_subs else "") + "）")
            if items:
                log(f"计划抓取 {len(plan)} 个专属条目（站点抓取数量上限 {max_pages}）")
            total_n = max(1, len(plan))
            for pi, item in enumerate(plan):
                if is_cancelled(tid):
                    break
                u = item.get("url") or site["url"]
                title_hint = item.get("title_hint") or ""
                mode = item.get("mode") or site_profiles.effective_mode(site, profile)
                log(f"--- 条目 {pi + 1}/{total_n}: {u}" + (f"（{title_hint[:50]}）" if title_hint else ""))
                try:
                    meta = crawl_topic(tid, u, title_hint=title_hint, source_name=site["name"], source_type="site", options={
                        "translate": bool(site.get("translate", True)),
                        "attachments": bool(site.get("attachments", True)),
                        "category_hint": site.get("category_hint", ""),
                        "mode": mode,
                        "skip_low_quality": True,
                        "prefetched_item": item,
                    }, stats=None)
                    total_topics += 1
                    site_topics += 1
                    with _TASK_LOCK:
                        t = _TASKS.get(tid)
                        if t:
                            t["topics"].append(f"{meta['date']}/{meta['topic']}")
                            t["stats"]["topics"] = total_topics
                            tr = meta.get("translation", {})
                            t["stats"]["translated"] = t["stats"].get("translated", 0) + int(tr.get("ok", 0) or 0)
                            t["stats"]["failed"] = t["stats"].get("failed", 0) + int(tr.get("failed", 0) or 0)
                            t["progress"] = int(((si + (pi + 1) / total_n) / n_sites) * 100)
                            t["stage"] = f"{site['name']} · 已完成 {pi + 1}/{total_n} 条"
                        save_tasks()
                except LowQualityPageError as e:
                    skipped += 1
                    site_skipped += 1
                    log(f"跳过无有效正文页面: {u} → {str(e)[:160]}")
                    with _TASK_LOCK:
                        t = _TASKS.get(tid)
                        if t:
                            t["stats"]["skipped"] = skipped
                            t["progress"] = int(((si + (pi + 1) / total_n) / n_sites) * 100)
                            t["stage"] = f"{site['name']} · 已跳过低价值页 {pi + 1}/{total_n}"
                        save_tasks()
                except Exception as e:  # noqa: BLE001
                    failed += 1
                    site_failed += 1
                    log(f"页面抓取失败: {u} → {str(e)[:160]}")
            log(f"站点完成：{site['name']} → 新增 {site_topics} 个主题，跳过 {site_skipped} 条，失败 {site_failed} 条")
            if site_topics == 0 and site_failed > 0:
                status = "failed"
        except Exception as e:  # noqa: BLE001
            status = "failed"
            failed += 1
            log(f"站点抓取失败: {site['name']} → {str(e)[:160]}")
        site["last_run"] = store.iso()
        site["last_status"] = status
        site["topic_count"] = int(site.get("topic_count", 0) or 0) + site_topics
        store.save_sites(sites)
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t:
            t["stats"]["errors"] = failed
            t["stats"]["skipped"] = skipped
    if is_cancelled(tid):
        with _TASK_LOCK:
            t = _TASKS.get(tid)
            if t:
                t["status"] = "cancelled"
                t["stage"] = "已停止"
                t["ended_at"] = store.iso()
        save_tasks()
        log("任务已停止")
        return
    log(f"站点抓取完成：共生成 {total_topics} 个主题，跳过 {skipped} 个低价值页面，失败 {failed} 次")
    if total_topics == 0 and skipped > 0 and failed == 0:
        log("提示：本次没有抓到有效正文页面（多为导航页/登录墙/纯脚本渲染页面），建议改用具体文章或视频详情页的网址。")
    if total_topics == 0 and failed > 0:
        raise RuntimeError("全部站点抓取失败，请检查网络或站点配置")


# ---------------------------------------------------------------------------
#  hot tasks
# ---------------------------------------------------------------------------

def run_hot_task(tid: str, source_ids: list | None = None, max_items: int | None = None) -> None:
    log = lambda m: log_line(tid, m)  # noqa: E731
    settings = store.load_settings()
    sources = store.load_hot_sources()
    if source_ids:
        chosen = [s for s in sources if s["id"] in source_ids]
    else:
        chosen = [s for s in sources if s.get("enabled", True)]
    if not chosen:
        raise RuntimeError("没有启用的热点源")
    log(f"热点抓取开始：{len(chosen)} 个热点源（{'、'.join(s['name'] for s in chosen)}）")
    n_src = len(chosen)
    total_topics, failed, skipped = 0, 0, 0
    for si, src in enumerate(chosen):
        if is_cancelled(tid):
            break
        log(f"===== 热点源 {si + 1}/{n_src}: {src['name']} =====")
        try:
            items = hot.fetch_hot_items(src)
        except Exception as e:  # noqa: BLE001
            failed += 1
            log(f"热点榜获取失败: {str(e)[:160]}")
            continue
        cap = int(max_items or src.get("max_items") or settings["hot"].get("default_max_items", 5))
        items = items[: max(1, cap)]
        log(f"获取到 {len(items)} 条热点，开始逐条采集（每条热点独立文件夹）")
        for ii, item in enumerate(items):
            if is_cancelled(tid):
                break
            log(f"--- 热点 {ii + 1}/{len(items)}: {item['title'][:60]}")
            # 兜底顺序：摘要 >= 20 字 → 官方摘要卡；没有摘要 → 榜单条目卡（标题/热度/链接）
            # 这样页面被登录墙、JS 空壳或反爬拦截时，也不会在内容库里留下「未抽取到有效正文」的空壳。
            summary_txt = (item.get("summary") or "").strip()
            if len(summary_txt) >= 20:
                hot_fb = site_profiles.build_feed_parsed({
                    "title": item.get("title") or "", "url": item.get("url") or "",
                    "summary": summary_txt, "published_at": item.get("published_at") or "",
                    "_fallback_kind": "summary", "_feed_source": src["name"],
                }, label=f"{src['name']} · 热点摘要")
            else:
                hot_fb = site_profiles.build_trend_parsed(item, source_name=src["name"])
            try:
                meta = crawl_topic(tid, item.get("url") or src["url"], title_hint=item["title"], source_name=src["name"], source_type="hot", options={
                    "translate": bool(src.get("translate", True)),
                    "attachments": bool(src.get("include_attachments", True)),
                    "skip_low_quality": True,
                    "prefetched_item": {"url": item.get("url") or "", "title_hint": item["title"], "feed_fallback": hot_fb},
                })
                total_topics += 1
                with _TASK_LOCK:
                    t = _TASKS.get(tid)
                    if t:
                        t["topics"].append(f"{meta['date']}/{meta['topic']}")
                        t["stats"]["topics"] = total_topics
                        tr = meta.get("translation", {})
                        t["stats"]["translated"] = t["stats"].get("translated", 0) + int(tr.get("ok", 0) or 0)
                        t["stats"]["failed"] = t["stats"].get("failed", 0) + int(tr.get("failed", 0) or 0)
                        t["progress"] = int(((si + (ii + 1) / max(1, len(items))) / n_src) * 100)
                        t["stage"] = f"{src['name']} · {ii + 1}/{len(items)} 条"
                    save_tasks()
            except LowQualityPageError as e:
                skipped += 1
                log(f"跳过无有效内容的热点: {item.get('title', '')[:40]} → {str(e)[:140]}")
                with _TASK_LOCK:
                    t = _TASKS.get(tid)
                    if t:
                        t["stats"]["skipped"] = skipped
                    save_tasks()
            except Exception as e:  # noqa: BLE001
                failed += 1
                log(f"热点采集失败: {item.get('title', '')[:40]} → {str(e)[:140]}")
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t:
            t["stats"]["errors"] = failed
            t["stats"]["skipped"] = skipped
    if is_cancelled(tid):
        with _TASK_LOCK:
            t = _TASKS.get(tid)
            if t:
                t["status"] = "cancelled"
                t["stage"] = "已停止"
                t["ended_at"] = store.iso()
        save_tasks()
        log("任务已停止")
        return
    log(f"热点抓取完成：共生成 {total_topics} 个主题，跳过低价值 {skipped} 条，失败 {failed} 次")
    if total_topics == 0:
        raise RuntimeError("所有热点源均未成功抓取，请检查网络或热点源配置")


# ---------------------------------------------------------------------------
#  manual re-translate / reclassify
# ---------------------------------------------------------------------------

def translate_topic_task(tid: str, date_str: str, topic: str) -> None:
    log = lambda m: log_line(tid, m)  # noqa: E731
    tdir = paths.OUTPUT_DIR / date_str / topic
    if not tdir.exists():
        raise RuntimeError("主题目录不存在")
    meta = store.read_json(tdir / "meta.json", {})
    log(f"重新翻译主题：{date_str}/{topic}")
    results = _do_translation(tid, tdir, log, progress_cb=lambda i, n: _set_progress(tid, int(i / max(1, n) * 100), f"翻译 {i}/{n}"))
    _write_translation_report(tdir, results)
    # 重新生成原版/翻译版 Word 文档，让译文版 Word 同步更新
    try:
        generate_topic_docx(tdir, log=log)
    except Exception as e:  # noqa: BLE001
        log(f"生成 Word 文档失败: {type(e).__name__}: {str(e)[:140]}")
    summary = _summarize_translation(results)
    meta["translation"] = summary
    meta["files"] = {"original": _count_files(tdir / "原版"), "translated": _count_files(tdir / "翻译版")}
    meta["has_translated"] = meta["files"]["translated"] > 0
    meta["updated_at"] = store.iso()
    store.write_json(tdir / "meta.json", meta)
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t:
            t["topics"] = [f"{date_str}/{topic}"]
            t["stats"]["topics"] = 1
            t["stats"]["translated"] = int(summary.get("ok", 0))
            t["stats"]["failed"] = int(summary.get("failed", 0))
    log(f"翻译完成：{summary}")


def reclassify_topic(date_str: str, topic: str) -> dict:
    tdir = paths.OUTPUT_DIR / date_str / topic
    if not tdir.exists():
        raise RuntimeError("主题目录不存在")
    meta = store.read_json(tdir / "meta.json", {})
    txt = ""
    mp = tdir / "原版" / "正文.md"
    if mp.exists():
        try:
            txt = extractor._md_to_plain(mp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            txt = mp.read_text(encoding="utf-8", errors="replace")
    tp = tdir / "原版" / "正文.txt"
    if not txt and tp.exists():
        txt = tp.read_text(encoding="utf-8", errors="replace")
    cls = classifier.classify(meta.get("title", topic), txt, meta.get("url", ""), meta.get("source", ""))
    meta["category"] = cls["category"]
    meta["tags"] = cls.get("tags", [])
    meta["summary"] = cls.get("summary", "")
    meta["score"] = cls.get("score", 0.5)
    meta["classification"] = {"by": cls.get("by"), "reason": cls.get("reason", "")}
    meta["updated_at"] = store.iso()
    store.write_json(tdir / "meta.json", meta)
    return meta


def _set_progress(tid: str, pct: int, stage: str | None = None) -> None:
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t:
            t["progress"] = max(0, min(100, int(pct)))
            if stage:
                t["stage"] = stage
    save_tasks()


# ---------------------------------------------------------------------------
#  public triggers
# ---------------------------------------------------------------------------

def trigger_sites(site_ids: list, count: int | None = None, title: str | None = None) -> str:
    sites = store.load_sites()
    names = [s["name"] for s in sites if s["id"] in site_ids]
    tid = new_task("sites", title or f"站点采集 · {'、'.join(names[:3])}{'…' if len(names) > 3 else ''}", {"site_ids": site_ids})
    submit_task(tid, lambda t: run_sites_task(t, site_ids, count))
    return tid


def trigger_hot(source_ids: list | None = None, max_items: int | None = None, title: str | None = None) -> str:
    sources = store.load_hot_sources()
    if source_ids:
        names = [s["name"] for s in sources if s["id"] in source_ids]
    else:
        names = [s["name"] for s in sources if s.get("enabled", True)]
    tid = new_task("hot", title or f"热点采集 · {'、'.join(names[:3])}{'…' if len(names) > 3 else ''}", {"source_ids": source_ids or []})
    submit_task(tid, lambda t: run_hot_task(t, source_ids, max_items))
    return tid


def trigger_translate_topic(date_str: str, topic: str) -> str:
    tid = new_task("translate", f"翻译主题 · {topic[:30]}", {"date": date_str, "topic": topic})
    submit_task(tid, lambda t: translate_topic_task(t, date_str, topic))
    return tid


def trigger_schedule(schedule: dict) -> str | None:
    tt = schedule.get("target_type")
    ids = schedule.get("target_ids") or []
    name = schedule.get("name", "定时任务")
    ts = store.now().strftime("%m-%d %H:%M")
    if tt == "hot_all":
        return trigger_hot(None, title=f"定时[{name}] {ts}")
    if tt == "hot_sources":
        if not ids:
            return None
        return trigger_hot(ids, title=f"定时[{name}] {ts}")
    if tt == "sites_all":
        site_ids = [s["id"] for s in store.load_sites() if s.get("enabled", True)]
        if not site_ids:
            return None
        return trigger_sites(site_ids, title=f"定时[{name}] {ts}")
    if tt == "sites":
        if not ids:
            return None
        return trigger_sites(ids, title=f"定时[{name}] {ts}")
    return None


# ---------------------------------------------------------------------------
#  library helpers
# ---------------------------------------------------------------------------

def quarantine_silent_videos() -> dict:
    """把内容库中无音轨/完全静音的视频移出到 data/archivebox/silent_videos_quarantine。

    不永久删除，原版与翻译版里的同名无声视频同步清理，并更新原版下载清单与 meta 计数。
    """
    video_exts = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".flv", ".m4v", ".ts", ".wmv"}
    moved_files = 0
    moved_bytes = 0
    kept_videos = 0
    unknown_videos = 0
    topics_updated = 0
    qroot = paths.ARCHIVEBOX_DIR / "silent_videos_quarantine"
    if not paths.OUTPUT_DIR.exists():
        return {"moved_files": 0, "moved_bytes": 0, "kept_videos": 0, "unknown_videos": 0, "topics_updated": 0}
    for date_dir in sorted([p for p in paths.OUTPUT_DIR.iterdir() if p.is_dir()]):
        for tdir in sorted([p for p in date_dir.iterdir() if p.is_dir()], key=lambda x: x.name):
            moved_names: dict[str, str] = {}
            changed = False
            for sub in ("原版", "翻译版"):
                root = tdir / sub
                if not root.exists():
                    continue
                for f in sorted([p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in video_exts]):
                    info = downloader.probe_video_audio(f)
                    if info.get("unknown"):
                        unknown_videos += 1
                        kept_videos += 1
                        continue
                    if info.get("audible"):
                        kept_videos += 1
                        continue
                    reason = "无音轨" if not info.get("has_audio") else "音轨完全静音"
                    try:
                        size = f.stat().st_size
                    except OSError:
                        size = 0
                    rel = f.relative_to(tdir)
                    qdest = qroot / date_dir.name / tdir.name / rel
                    qdest.parent.mkdir(parents=True, exist_ok=True)
                    if qdest.exists():
                        qdest = qdest.with_name(qdest.stem + "_" + str(int(time.time())) + qdest.suffix)
                    try:
                        shutil.move(str(f), str(qdest))
                    except Exception:
                        continue
                    moved_files += 1
                    moved_bytes += size
                    changed = True
                    label = f"{sub}：{f.relative_to(tdir / sub)}（{reason}）"
                    moved_names.setdefault(f.name, label)
                for d in sorted([p for p in root.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True):
                    try:
                        d.rmdir()
                    except OSError:
                        pass
            if changed:
                manifest_path = tdir / "原版" / "下载清单.json"
                if manifest_path.exists():
                    manifest = store.read_json(manifest_path, [])
                    if isinstance(manifest, list):
                        for item in manifest:
                            if (isinstance(item, dict) and item.get("kind") == "视频"
                                    and item.get("status") in ("downloaded", "ok") and item.get("name") in moved_names):
                                item["status"] = "quarantined"
                                item["reason"] = "视频没有声音，已移出内容库到隔离区"
                                item["quarantined_to"] = str(qroot / date_dir.name / tdir.name).replace("\\", "/")
                        store.write_json(manifest_path, manifest)
                meta_path = tdir / "meta.json"
                if meta_path.exists():
                    meta = store.read_json(meta_path, {})
                    if meta:
                        files = {"original": _count_files(tdir / "原版"), "translated": _count_files(tdir / "翻译版")}
                        meta["files"] = files
                        meta["has_original"] = files["original"] > 0
                        meta["has_translated"] = files["translated"] > 0
                        meta["silent_videos_cleaned_at"] = store.iso()
                        store.write_json(meta_path, meta)
                topics_updated += 1
    return {
        "moved_files": moved_files,
        "moved_bytes": moved_bytes,
        "kept_videos": kept_videos,
        "unknown_videos": unknown_videos,
        "topics_updated": topics_updated,
        "quarantine_dir": str(qroot.relative_to(paths.ROOT)).replace("\\", "/"),
    }


def cleanup_output_artifacts() -> dict:
    """Move ArchiveBox mirrored site assets out of output/ and quarantine program files.

    Nothing is permanently deleted: snapshots go to data/archivebox/topic_snapshots/<date>/<topic>/ArchiveBox,
    leftover js/css/fonts go to data/archivebox/quarantine/<date>/<topic>/...
    """
    moved_snapshots = 0
    moved_snapshot_files = 0
    moved_snapshot_bytes = 0
    quarantined_files = 0
    quarantined_bytes = 0
    topics_updated = 0
    if not paths.OUTPUT_DIR.exists():
        return {"moved_snapshots": 0, "moved_snapshot_files": 0, "moved_snapshot_bytes": 0,
                "quarantined_files": 0, "quarantined_bytes": 0, "topics_updated": 0, "remaining_files": 0}
    for date_dir in sorted([p for p in paths.OUTPUT_DIR.iterdir() if p.is_dir()]):
        for tdir in sorted([p for p in date_dir.iterdir() if p.is_dir()], key=lambda x: x.name):
            changed = False
            migrated_dest = None
            src_snap = tdir / "原版" / "ArchiveBox"
            if src_snap.exists():
                n_files = sum(1 for f in src_snap.rglob("*") if f.is_file())
                n_bytes = sum(f.stat().st_size for f in src_snap.rglob("*") if f.is_file())
                dest = paths.ARCHIVEBOX_DIR / "topic_snapshots" / date_dir.name / tdir.name / "ArchiveBox"
                if dest.exists():
                    dest = dest.parent / f"ArchiveBox_migrated_{int(time.time())}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_snap), str(dest))
                migrated_dest = dest
                moved_snapshots += 1
                moved_snapshot_files += n_files
                moved_snapshot_bytes += n_bytes
                changed = True
            # quarantine any leftover program assets outside ArchiveBox
            for sub in ("原版", "翻译版"):
                root = tdir / sub
                if not root.exists():
                    continue
                for f in list(root.rglob("*")):
                    if not f.is_file() or f.suffix.lower() not in PROGRAM_EXTS:
                        continue
                    try:
                        size = f.stat().st_size
                    except OSError:
                        size = 0
                    rel = f.relative_to(tdir)
                    qdest = paths.ARCHIVEBOX_DIR / "quarantine" / date_dir.name / tdir.name / rel
                    qdest.parent.mkdir(parents=True, exist_ok=True)
                    if qdest.exists():
                        qdest = qdest.with_name(qdest.stem + "_" + str(int(time.time())) + qdest.suffix)
                    shutil.move(str(f), str(qdest))
                    quarantined_files += 1
                    quarantined_bytes += size
                    changed = True
                # remove now-empty subdirectories (keep 原版/翻译版 roots)
                for d in sorted([p for p in root.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True):
                    try:
                        d.rmdir()
                    except OSError:
                        pass
            meta_path = tdir / "meta.json"
            if meta_path.exists():
                meta = store.read_json(meta_path, {})
                if meta:
                    files = {"original": _count_files(tdir / "原版"), "translated": _count_files(tdir / "翻译版")}
                    meta["files"] = files
                    meta["has_original"] = True
                    meta["has_translated"] = files["translated"] > 0
                    if src_snap.exists() or changed:
                        abx = dict(meta.get("archivebox") or {})
                        abx["skipped"] = True
                        abx["ok"] = bool(abx.get("ok", False))
                        abx.pop("files", None)
                        abx["location"] = str(migrated_dest.relative_to(paths.ROOT)).replace("\\", "/") if migrated_dest else abx.get("location", "")
                        abx["files_in_library"] = 0
                        meta["archivebox"] = abx
                        meta["cleaned_at"] = store.iso()
                    store.write_json(meta_path, meta)
                    topics_updated += 1
    remaining = 0
    for f in paths.OUTPUT_DIR.rglob("*"):
        if f.is_file():
            remaining += 1
    return {
        "moved_snapshots": moved_snapshots,
        "moved_snapshot_files": moved_snapshot_files,
        "moved_snapshot_bytes": moved_snapshot_bytes,
        "quarantined_files": quarantined_files,
        "quarantined_bytes": quarantined_bytes,
        "topics_updated": topics_updated,
        "remaining_files": remaining,
    }


def topic_detail(date_str: str, topic: str) -> dict:
    tdir = paths.OUTPUT_DIR / date_str / topic
    if not tdir.exists() or not tdir.is_dir():
        raise FileNotFoundError("主题不存在")
    meta = store.read_json(tdir / "meta.json", {"date": date_str, "topic": topic, "title": topic})
    files = {"original": [], "translated": []}
    for key, sub in (("original", "原版"), ("translated", "翻译版")):
        root = tdir / sub
        if root.exists():
            for f in sorted(_iter_visible_files(root)):
                rel = str(f.relative_to(paths.OUTPUT_DIR)).replace("\\", "/")
                files[key].append({"path": rel, "name": f.name, "sub": f.parent.name, "size": f.stat().st_size,
                                   "kind": extractor.kind_of(f.name) or ("网页" if f.suffix.lower() == ".html" else "文件")})
    has_report = (tdir / "翻译结果.json").exists()
    report = store.read_json(tdir / "翻译结果.json", {}) if has_report else {}
    return {"meta": meta, "files": files, "report": report}


def library_scan() -> dict:
    dates = []
    if paths.OUTPUT_DIR.exists():
        for d in sorted([p for p in paths.OUTPUT_DIR.iterdir() if p.is_dir()], reverse=True):
            topics = []
            for t in sorted([p for p in d.iterdir() if p.is_dir()], key=lambda x: x.name):
                meta = store.read_json(t / "meta.json", {"date": d.name, "topic": t.name, "title": t.name, "category": "其他"})
                meta.setdefault("date", d.name)
                meta.setdefault("topic", t.name)
                meta["topic"] = t.name
                files = {"original": _count_files(t / "原版"), "translated": _count_files(t / "翻译版")}
                meta["files"] = files
                meta["has_translated"] = files["translated"] > 0
                topics.append(meta)
            dates.append({"date": d.name, "count": len(topics), "topics": topics})
    return {"dates": dates}


def stats_overview() -> dict:
    total_topics = 0
    total_files = 0
    total_bytes = 0
    today_topics = 0
    today_files = 0
    today = store.today_str()
    if paths.OUTPUT_DIR.exists():
        for d in paths.OUTPUT_DIR.iterdir():
            if not d.is_dir():
                continue
            for t in d.iterdir():
                if not t.is_dir():
                    continue
                total_topics += 1
                n_files = _count_files(t)
                total_files += n_files
                if d.name == today:
                    today_topics += 1
                    today_files += n_files
                for f in t.rglob("*"):
                    if f.is_file() and not _is_program_artifact(f, t):
                        try:
                            total_bytes += f.stat().st_size
                        except OSError:
                            pass
    return {"today": today, "today_topics": today_topics, "today_files": today_files,
            "total_topics": total_topics, "total_files": total_files, "total_bytes": total_bytes}


def retranslate_and_update_meta(date_str: str, topic: str) -> dict:
    return reclassify_topic(date_str, topic) if False else {}