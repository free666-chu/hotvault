from __future__ import annotations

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
from urllib.parse import urlparse

import requests

from . import archiver, classifier, downloader, extractor, hot, llm, paths, scraper, store, translator

_TASK_LOCK = threading.RLock()
_TASKS: dict = {}
_CANCEL: set = set()
_EXECUTOR = ThreadPoolExecutor(max_workers=3, thread_name_prefix="hv-task")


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


def _prepare_topic_dirs(tdir: Path) -> None:
    for sub in ("原版/图片", "原版/附件", "原版/ArchiveBox", "翻译版/图片", "翻译版/附件"):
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
    return sum(1 for f in root.rglob("*") if f.is_file())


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
    for ln in text.splitlines():
        if ln.startswith("> "):
            continue
        ln = re.sub(r"^#{1,6}\s*", "", ln)
        ln = re.sub(r"\*\*(.*?)\*\*", r"\1", ln)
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


# ---------------------------------------------------------------------------
#  one topic pipeline
# ---------------------------------------------------------------------------

def crawl_topic(tid: str, url: str, title_hint: str = "", source_name: str = "", source_type: str = "site",
                options: dict | None = None, date_str: str | None = None, stats: dict | None = None) -> dict:
    settings = store.load_settings()
    opts = {
        "translate": True, "attachments": True, "archivebox": True,
        "mode": settings["crawl"].get("default_mode", "auto"),
        "category_hint": "",
        "max_images": int(settings["crawl"].get("max_images", 12)),
        "max_attachment_mb": int(settings["crawl"].get("max_attachment_mb", 80)),
        "timeout": int(settings["crawl"].get("request_timeout", 25)),
    }
    opts.update(options or {})
    date_str = date_str or store.today_str()
    log = lambda m: log_line(tid, m)  # noqa: E731
    log(f"抓取页面: {url}")
    page = scraper.fetch_page(url, mode=opts["mode"], timeout=opts["timeout"])
    fallback = False
    if not page["ok"]:
        if source_type == "hot":
            fallback = True
            log(f"页面抓取失败（{page.get('error', '')[:120]}），改为保存热点条目信息")
        else:
            raise RuntimeError(f"页面抓取失败: {page.get('error', '')[:200]}")
    final_url = page.get("url") or url
    parsed = extractor.parse_page(page.get("html", ""), final_url) if not fallback else {
        "title": title_hint, "description": "", "published_at": "", "main_text": "",
        "clean_html": "", "links": [], "attachments": [], "images": [],
    }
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
        (orig / "正文.txt").write_text(info_md, encoding="utf-8")
        html_doc = f"<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\"><title>{title}</title></head><body>{info_md.replace(chr(10), '<br>')}</body></html>"
        (orig / "网页.html").write_text(html_doc, encoding="utf-8")
        main_text = info_md
    else:
        (orig / "网页.html").write_text(page.get("html", ""), encoding="utf-8")
        raw_text = parsed.get("main_text") or parsed.get("description") or ""
        if len(raw_text) > 8000:
            main_text = raw_text[:8000].rstrip() + "\n\n（正文过长，已截断为前 8000 字，完整内容见 原版/网页.html）"
        else:
            main_text = raw_text
        md = f"# {title}\n\n> 来源：{final_url}\n> 抓取时间：{now}\n"
        if parsed.get("published_at"):
            md += f"> 发布时间：{parsed['published_at']}\n"
        md += f"\n{main_text}\n"
        (orig / "正文.md").write_text(md, encoding="utf-8")
        (orig / "正文.txt").write_text(main_text, encoding="utf-8")
        store.write_json(orig / "页面信息.json", {
            "title": parsed.get("title") or title, "url": final_url, "requested_url": url,
            "status": page.get("status"), "mode_used": page.get("mode_used"),
            "fetched_at": now, "description": parsed.get("description", ""),
            "published_at": parsed.get("published_at", ""), "source": source_name,
        })

    # ---- download attachments & images ----
    manifest = []
    if opts["attachments"] and not fallback:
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
                    else:
                        manifest.append({"url": r["url"], "kind": r["kind"], "name": r.get("name", ""), "size": 0, "status": "failed", "error": r.get("error", "")})
            ok_n = sum(1 for m in manifest if m["status"] == "downloaded")
            bad_n = len(manifest) - ok_n
            log(f"附件下载完成：成功 {ok_n} 个，失败 {bad_n} 个")
            if stats is not None:
                stats["files"] = stats.get("files", 0) + ok_n
    elif fallback:
        pass
    if manifest:
        store.write_json(orig / "下载清单.json", manifest)

    # ---- ArchiveBox snapshot ----
    abx_info = {"ok": False, "skipped": True}
    if opts["archivebox"] and settings["crawl"].get("use_archivebox", True) and not fallback:
        try:
            abx_info = archiver.take_snapshot(final_url if final_url.startswith("http") else url, orig / "ArchiveBox", timeout=75, log=log)
            abx_info["skipped"] = False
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
        # convenience plain-text version
        t_md = trans / "正文.md"
        if t_md.exists():
            try:
                (trans / "正文.txt").write_text(_strip_md(t_md.read_text(encoding="utf-8")), encoding="utf-8")
            except Exception:
                pass
    elif opts["translate"]:
        log("翻译功能已在系统设置中关闭")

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

def _pick_site_links(parsed_links: list, base_url: str, max_extra: int) -> list:
    base_host = urlparse(base_url).netloc.lower().replace("www.", "")
    scored = []
    seen = set()
    for l in parsed_links:
        u = l.get("url", "")
        if not u or u in seen:
            continue
        p = urlparse(u)
        host = p.netloc.lower().replace("www.", "")
        if host != base_host:
            continue
        path = p.path or "/"
        low = path.lower()
        if any(low.endswith(ext) for ext in extractor.EXT_KINDS.keys()):
            continue
        if re.search(r"/(login|register|signin|signup|about|contact|privacy|terms|tag|tags|category|search|user|member|author|download|app)(/|$|\.)", low):
            continue
        if low in ("/", ""):
            continue
        score = 0
        if re.search(r"/(article|news|post|p/|detail|a/|doc|content|story|read)", low):
            score += 3
        if re.search(r"\d{4,}|/\d{4}[-/]\d{2}", low):
            score += 2
        if len(l.get("text", "")) >= 12:
            score += 2
        if len([x for x in low.split("/") if x]) > 5:
            score -= 2
        if low.endswith((".html", ".htm", ".shtml")):
            score += 1
        seen.add(u)
        scored.append((score, u))
    scored.sort(key=lambda x: -x[0])
    return [u for _, u in scored[:max(0, max_extra)]]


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
        try:
            page = scraper.fetch_page(site["url"], mode=site.get("mode", "auto"), timeout=int(settings["crawl"].get("request_timeout", 25)))
            if not page["ok"]:
                raise RuntimeError(page.get("error") or "首页抓取失败")
            parsed = extractor.parse_page(page.get("html", ""), page.get("url") or site["url"])
            max_pages = max(1, int(site.get("max_pages") or settings["crawl"].get("default_max_pages", 4)))
            urls = [page.get("url") or site["url"]]
            for u in _pick_site_links(parsed.get("links", []), page.get("url") or site["url"], max_pages - 1):
                if u not in urls:
                    urls.append(u)
            log(f"计划抓取 {len(urls)} 个页面（站点抓取数量上限 {max_pages}）")
            for pi, u in enumerate(urls):
                if is_cancelled(tid):
                    break
                log(f"--- 页面 {pi + 1}/{len(urls)}: {u}")
                try:
                    meta = crawl_topic(tid, u, title_hint="", source_name=site["name"], source_type="site", options={
                        "translate": bool(site.get("translate", True)),
                        "attachments": bool(site.get("attachments", True)),
                        "category_hint": site.get("category_hint", ""),
                        "mode": site.get("mode", "auto"),
                    }, stats=None)
                    total_topics += 1
                    with _TASK_LOCK:
                        t = _TASKS.get(tid)
                        if t:
                            t["topics"].append(f"{meta['date']}/{meta['topic']}")
                            t["stats"]["topics"] = total_topics
                            tr = meta.get("translation", {})
                            t["stats"]["translated"] = t["stats"].get("translated", 0) + int(tr.get("ok", 0) or 0)
                            t["stats"]["failed"] = t["stats"].get("failed", 0) + int(tr.get("failed", 0) or 0)
                            t["progress"] = int(((si + (pi + 1) / len(urls)) / n_sites) * 100)
                            t["stage"] = f"{site['name']} · 已完成 {pi + 1}/{len(urls)} 页"
                        save_tasks()
                except Exception as e:  # noqa: BLE001
                    failed += 1
                    log(f"页面抓取失败: {u} → {str(e)[:160]}")
        except Exception as e:  # noqa: BLE001
            status = "failed"
            failed += 1
            log(f"站点抓取失败: {site['name']} → {str(e)[:160]}")
        site["last_run"] = store.iso()
        site["last_status"] = status
        site["topic_count"] = int(site.get("topic_count", 0) or 0) + total_topics
        store.save_sites(sites)
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t:
            t["stats"]["errors"] = failed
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
    log(f"站点抓取完成：共生成 {total_topics} 个主题，失败 {failed} 次")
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
    total_topics, failed = 0, 0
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
            try:
                meta = crawl_topic(tid, item.get("url") or src["url"], title_hint=item["title"], source_name=src["name"], source_type="hot", options={
                    "translate": bool(src.get("translate", True)),
                    "attachments": bool(src.get("include_attachments", True)),
                    "archivebox": True,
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
            except Exception as e:  # noqa: BLE001
                failed += 1
                log(f"热点采集失败: {item.get('title', '')[:40]} → {str(e)[:140]}")
    with _TASK_LOCK:
        t = _TASKS.get(tid)
        if t:
            t["stats"]["errors"] = failed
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
    log(f"热点抓取完成：共生成 {total_topics} 个主题，失败 {failed} 次")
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
    tp = tdir / "原版" / "正文.txt"
    if tp.exists():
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

def topic_detail(date_str: str, topic: str) -> dict:
    tdir = paths.OUTPUT_DIR / date_str / topic
    if not tdir.exists() or not tdir.is_dir():
        raise FileNotFoundError("主题不存在")
    meta = store.read_json(tdir / "meta.json", {"date": date_str, "topic": topic, "title": topic})
    files = {"original": [], "translated": []}
    for key, sub in (("original", "原版"), ("translated", "翻译版")):
        root = tdir / sub
        if root.exists():
            for f in sorted(root.rglob("*")):
                if f.is_file():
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
                    if f.is_file():
                        try:
                            total_bytes += f.stat().st_size
                        except OSError:
                            pass
    return {"today": today, "today_topics": today_topics, "today_files": today_files,
            "total_topics": total_topics, "total_files": total_files, "total_bytes": total_bytes}


def retranslate_and_update_meta(date_str: str, topic: str) -> dict:
    return reclassify_topic(date_str, topic) if False else {}