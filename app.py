from __future__ import annotations

import copy
import mimetypes
import os
import subprocess
import sys
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from hv import archiver, classifier, extractor, file_classifier, hot, llm, paths, pipeline, scheduler, scraper, site_profiles, store, translator, video_translate, voice_learn

TEXT_EXTS = {".txt", ".md", ".markdown", ".json", ".jsonl", ".html", ".htm", ".csv", ".tsv", ".xml", ".srt", ".vtt", ".ass", ".ssa", ".lrc", ".py", ".log", ".yml", ".yaml", ".ini", ".css", ".js"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".avif"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    paths.ensure_dirs()
    pipeline.load_tasks()
    video_translate.load_jobs()
    try:
        scheduler.manager.start()
    except Exception as e:  # noqa: BLE001
        print(f"[HotVault] scheduler start failed: {e}", flush=True)
    yield


video_translate.load_jobs()
voice_learn._ensure_dirs()
voice_learn.sync_engine_roles()
app = FastAPI(title="HotVault · 热点采集归档翻译台", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(paths.WEB_DIR)), name="static")
app.mount("/vt-media", StaticFiles(directory=str(video_translate.OUTPUT_DIR)), name="vt_media")
app.mount("/voice-media", StaticFiles(directory=str(voice_learn.PROFILES_DIR)), name="voice_media")


def _find(items: list, item_id: str):
    for x in items:
        if x.get("id") == item_id:
            return x
    return None


def _masked_settings() -> dict:
    s = store.load_settings()
    out = copy.deepcopy(s)
    key = out["llm"].get("api_key", "")
    out["llm"]["api_key"] = ""
    out["llm"]["has_key"] = bool(key)
    out["llm"]["key_hint"] = (key[:3] + "••••" + key[-4:]) if len(key) > 8 else ("••••" if key else "")
    return out


def _safe_out_path(rel: str) -> Path:
    rel = (rel or "").replace("\\", "/").lstrip("/")
    base = paths.OUTPUT_DIR.resolve()
    p = (paths.OUTPUT_DIR / rel).resolve()
    if not str(p).startswith(str(base) + os.sep) and p != base:
        raise HTTPException(400, "非法路径")
    if not p.exists():
        raise HTTPException(404, "文件不存在")
    return p


# ---------------------------------------------------------------------------
#  frontend
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    return FileResponse(str(paths.WEB_DIR / "index.html"), media_type="text/html; charset=utf-8")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


# ---------------------------------------------------------------------------
#  overview
# ---------------------------------------------------------------------------

@app.get("/api/overview")
def overview():
    stats = pipeline.stats_overview()
    sites = store.load_sites()
    sources = store.load_hot_sources()
    schedules = scheduler.manager.jobs_snapshot()
    lib = pipeline.library_scan()
    today_topics = next((d["topics"] for d in lib["dates"] if d["date"] == stats["today"]), [])
    try:
        abx = archiver.collection_info()
    except Exception:
        abx = {"version": "0.9.77", "initialized": False}
    tr_info = translator.engine_info()
    vt_info = video_translate.engine_info()
    engines = {
        "scrapling": {"ok": True, "version": _scrapling_version()},
        "archivebox": {"ok": bool(abx.get("initialized")), "version": abx.get("version", "")},
        "lingua": {"ok": bool(tr_info.get("ok")), "version": tr_info.get("version", ""),
                   "models": tr_info.get("models", []), "engine": tr_info.get("engine", "")},
        "videotrans": {"ok": bool(vt_info.get("ok")), "version": vt_info.get("version", ""),
                       "active_jobs": vt_info.get("active_jobs", 0)},
        "llm": {"ok": llm.is_configured(), "model": store.load_settings()["llm"].get("model", ""),
                "base_url": store.load_settings()["llm"].get("base_url", "")},
    }
    return {
        "stats": stats,
        "engines": engines,
        "counts": {"sites": len(sites), "sites_enabled": sum(1 for s in sites if s.get("enabled", True)),
                   "hot_sources": len(sources), "hot_enabled": sum(1 for s in sources if s.get("enabled", True)),
                   "schedules": len(schedules), "schedules_enabled": sum(1 for s in schedules if s.get("enabled"))},
        "today_topics": today_topics[:8],
        "recent_tasks": pipeline.list_tasks(8),
        "archivebox": abx,
        "paths": {"root": str(paths.ROOT), "output": str(paths.OUTPUT_DIR), "data": str(paths.DATA_DIR)},
    }


def _scrapling_version() -> str:
    try:
        import scrapling
        return getattr(scrapling, "__version__", "0.5.4")
    except Exception:
        return "0.5.4"


# ---------------------------------------------------------------------------
#  sites
# ---------------------------------------------------------------------------

@app.get("/api/sites")
def api_sites():
    sites = store.load_sites()
    for s in sites:
        s["profile"] = site_profiles.describe_site(s)
    return {"sites": sites, "default_count": store.load_settings()["crawl"].get("max_sites_per_run", 3)}


@app.post("/api/sites")
def api_site_create(payload: dict = Body(...)):
    name = str(payload.get("name", "")).strip()
    url = str(payload.get("url", "")).strip()
    if not name or not url:
        raise HTTPException(400, "站点名称和网址不能为空")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    sites = store.load_sites()
    site = {
        "id": store.new_id("site_"), "name": name, "url": url,
        "mode": payload.get("mode", "auto") if payload.get("mode") in ("auto", "http", "browser") else "auto",
        "max_pages": max(1, min(100, int(payload.get("max_pages") or 3))),
        "enabled": bool(payload.get("enabled", True)),
        "translate": bool(payload.get("translate", True)),
        "attachments": bool(payload.get("attachments", True)),
        "include_subdomains": bool(payload.get("include_subdomains", True)),
        "category_hint": str(payload.get("category_hint", "")).strip(),
        "created_at": store.iso(), "last_run": "", "last_status": "", "topic_count": 0,
    }
    sites.append(site)
    store.save_sites(sites)
    site["profile"] = site_profiles.describe_site(site)
    return {"ok": True, "site": site}


@app.put("/api/sites/{site_id}")
def api_site_update(site_id: str, payload: dict = Body(...)):
    sites = store.load_sites()
    site = _find(sites, site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    for k in ("name", "url", "mode", "category_hint"):
        if k in payload and payload[k] is not None:
            site[k] = str(payload[k]).strip()
    if "max_pages" in payload:
        site["max_pages"] = max(1, min(100, int(payload["max_pages"] or 1)))
    for k in ("enabled", "translate", "attachments", "include_subdomains"):
        if k in payload:
            site[k] = bool(payload[k])
    store.save_sites(sites)
    site["profile"] = site_profiles.describe_site(site)
    return {"ok": True, "site": site}


@app.delete("/api/sites/{site_id}")
def api_site_delete(site_id: str):
    sites = store.load_sites()
    new = [s for s in sites if s["id"] != site_id]
    if len(new) == len(sites):
        raise HTTPException(404, "站点不存在")
    store.save_sites(new)
    return {"ok": True}


@app.post("/api/sites/run")
def api_sites_run(payload: dict = Body(...)):
    ids = payload.get("ids") or []
    if not ids:
        raise HTTPException(400, "请至少选择一个站点")
    count = payload.get("count")
    if count is not None:
        count = max(1, int(count))
    tid = pipeline.trigger_sites(ids, count)
    return {"ok": True, "task_id": tid}


@app.post("/api/sites/{site_id}/run")
def api_site_run(site_id: str):
    sites = store.load_sites()
    site = _find(sites, site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    tid = pipeline.trigger_sites([site_id], 1, title=f"站点采集 · {site['name']}")
    return {"ok": True, "task_id": tid}


# ---------------------------------------------------------------------------
#  tasks
# ---------------------------------------------------------------------------

@app.get("/api/tasks")
def api_tasks(limit: int = 60):
    return {"tasks": pipeline.list_tasks(limit)}


@app.get("/api/tasks/{tid}")
def api_task(tid: str):
    t = pipeline.get_task(tid)
    if not t:
        raise HTTPException(404, "任务不存在")
    return t


@app.post("/api/tasks/{tid}/cancel")
def api_task_cancel(tid: str):
    ok = pipeline.cancel_task(tid)
    return {"ok": ok}


@app.post("/api/tasks/clear")
def api_tasks_clear():
    return {"ok": True, "removed": pipeline.clear_finished_tasks()}


# ---------------------------------------------------------------------------
#  hot sources
# ---------------------------------------------------------------------------

@app.get("/api/hot/sources")
def api_hot_sources():
    return {"sources": store.load_hot_sources(), "default_max_items": store.load_settings()["hot"].get("default_max_items", 5)}


@app.post("/api/hot/sources")
def api_hot_create(payload: dict = Body(...)):
    name = str(payload.get("name", "")).strip()
    url = str(payload.get("url", "")).strip()
    if not name or not url:
        raise HTTPException(400, "热点源名称和 URL 不能为空")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    kind = str(payload.get("kind", "auto")).lower()
    if kind not in ("auto", "weibo", "zhihu", "baidu", "bilibili", "toutiao", "rss", "json", "html",
                    "roblox", "steam", "netflix", "dailymotion", "wattpad", "issuu", "stackexchange"):
        kind = "auto"
    sources = store.load_hot_sources()
    src = {
        "id": store.new_id("hot_"), "name": name, "url": url, "kind": kind,
        "enabled": bool(payload.get("enabled", True)),
        "max_items": max(1, min(50, int(payload.get("max_items") or 5))),
        "include_attachments": bool(payload.get("include_attachments", True)),
        "translate": bool(payload.get("translate", True)),
        "item_selector": str(payload.get("item_selector", "")).strip(),
        "builtin": False,
    }
    sources.append(src)
    store.save_hot_sources(sources)
    return {"ok": True, "source": src}


@app.put("/api/hot/sources/{source_id}")
def api_hot_update(source_id: str, payload: dict = Body(...)):
    sources = store.load_hot_sources()
    src = _find(sources, source_id)
    if not src:
        raise HTTPException(404, "热点源不存在")
    for k in ("name", "url", "kind", "item_selector"):
        if k in payload and payload[k] is not None:
            src[k] = str(payload[k]).strip()
    if "max_items" in payload:
        src["max_items"] = max(1, min(50, int(payload["max_items"] or 5)))
    for k in ("enabled", "include_attachments", "translate"):
        if k in payload:
            src[k] = bool(payload[k])
    store.save_hot_sources(sources)
    return {"ok": True, "source": src}


@app.delete("/api/hot/sources/{source_id}")
def api_hot_delete(source_id: str):
    sources = store.load_hot_sources()
    src = _find(sources, source_id)
    if not src:
        raise HTTPException(404, "热点源不存在")
    if src.get("builtin"):
        raise HTTPException(400, "内置热点源不可删除，可关闭其启用开关")
    store.save_hot_sources([s for s in sources if s["id"] != source_id])
    return {"ok": True}


@app.post("/api/hot/sources/{source_id}/preview")
def api_hot_preview(source_id: str):
    sources = store.load_hot_sources()
    src = _find(sources, source_id)
    if not src:
        raise HTTPException(404, "热点源不存在")
    try:
        items = hot.fetch_hot_items(src, limit=10)
        return {"ok": True, "items": items}
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(e)[:300], "items": []}, status_code=200)


@app.post("/api/hot/sources/{source_id}/run")
def api_hot_run_one(source_id: str):
    sources = store.load_hot_sources()
    src = _find(sources, source_id)
    if not src:
        raise HTTPException(404, "热点源不存在")
    tid = pipeline.trigger_hot([source_id], title=f"热点采集 · {src['name']}")
    return {"ok": True, "task_id": tid}


@app.post("/api/hot/run")
def api_hot_run(payload: dict = Body(default={})):
    ids = (payload or {}).get("ids") or None
    tid = pipeline.trigger_hot(ids)
    return {"ok": True, "task_id": tid}


# ---------------------------------------------------------------------------
#  schedules
# ---------------------------------------------------------------------------

@app.get("/api/schedules")
def api_schedules():
    return {"schedules": scheduler.manager.jobs_snapshot()}


@app.post("/api/schedules")
def api_schedule_create(payload: dict = Body(...)):
    name = str(payload.get("name", "")).strip() or "未命名定时任务"
    try:
        cron = scheduler.validate_cron(payload.get("cron", ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    target_type = payload.get("target_type", "hot_all")
    if target_type not in ("hot_all", "hot_sources", "sites_all", "sites"):
        raise HTTPException(400, "无效的任务目标")
    schedules = store.load_schedules()
    sch = {"id": store.new_id("sch_"), "name": name, "cron": cron, "target_type": target_type,
           "target_ids": payload.get("target_ids") or [], "enabled": bool(payload.get("enabled", True)),
           "created_at": store.iso(), "last_run": "", "last_result": ""}
    schedules.append(sch)
    store.save_schedules(schedules)
    scheduler.manager.reload()
    return {"ok": True, "schedule": sch}


@app.put("/api/schedules/{sid}")
def api_schedule_update(sid: str, payload: dict = Body(...)):
    schedules = store.load_schedules()
    sch = _find(schedules, sid)
    if not sch:
        raise HTTPException(404, "定时任务不存在")
    if "name" in payload:
        sch["name"] = str(payload["name"]).strip() or sch["name"]
    if "cron" in payload:
        try:
            sch["cron"] = scheduler.validate_cron(payload["cron"])
        except ValueError as e:
            raise HTTPException(400, str(e))
    if "target_type" in payload and payload["target_type"] in ("hot_all", "hot_sources", "sites_all", "sites"):
        sch["target_type"] = payload["target_type"]
    if "target_ids" in payload:
        sch["target_ids"] = payload["target_ids"] or []
    if "enabled" in payload:
        sch["enabled"] = bool(payload["enabled"])
    store.save_schedules(schedules)
    scheduler.manager.reload()
    return {"ok": True, "schedule": sch}


@app.delete("/api/schedules/{sid}")
def api_schedule_delete(sid: str):
    schedules = store.load_schedules()
    if not _find(schedules, sid):
        raise HTTPException(404, "定时任务不存在")
    store.save_schedules([s for s in schedules if s["id"] != sid])
    scheduler.manager.reload()
    return {"ok": True}


@app.post("/api/schedules/{sid}/toggle")
def api_schedule_toggle(sid: str):
    schedules = store.load_schedules()
    sch = _find(schedules, sid)
    if not sch:
        raise HTTPException(404, "定时任务不存在")
    sch["enabled"] = not bool(sch.get("enabled"))
    store.save_schedules(schedules)
    scheduler.manager.reload()
    return {"ok": True, "enabled": sch["enabled"]}


@app.post("/api/schedules/{sid}/run")
def api_schedule_run(sid: str):
    schedules = store.load_schedules()
    sch = _find(schedules, sid)
    if not sch:
        raise HTTPException(404, "定时任务不存在")
    tid = pipeline.trigger_schedule(sch)
    if not tid:
        raise HTTPException(400, "任务目标为空，无法执行")
    sch["last_run"] = store.iso()
    sch["last_result"] = f"手动触发任务 {tid}"
    store.save_schedules(schedules)
    return {"ok": True, "task_id": tid}


# ---------------------------------------------------------------------------
#  categories
# ---------------------------------------------------------------------------

@app.get("/api/categories")
def api_categories():
    return store.load_categories()


@app.post("/api/categories")
def api_category_create(payload: dict = Body(...)):
    data = store.load_categories()
    name = str(payload.get("name", "")).strip()
    if not name:
        raise HTTPException(400, "分类名称不能为空")
    if any(c["name"] == name for c in data["categories"]):
        raise HTTPException(400, "分类名称已存在")
    cats = payload.get("keywords") or []
    if isinstance(cats, str):
        cats = [x.strip() for x in cats.replace("，", ",").split(",") if x.strip()]
    cat = {"id": store.new_id("cat_"), "name": name, "description": str(payload.get("description", "")).strip(),
           "keywords": cats, "exclude_keywords": payload.get("exclude_keywords") or [],
           "resource_types": payload.get("resource_types") or ["文本", "图片"], "min_words": int(payload.get("min_words") or 0)}
    data["categories"].insert(max(0, len(data["categories"]) - 1), cat)
    store.save_categories(data)
    return {"ok": True, "category": cat}


@app.put("/api/categories/{cid}")
def api_category_update(cid: str, payload: dict = Body(...)):
    data = store.load_categories()
    cat = _find(data["categories"], cid)
    if not cat:
        raise HTTPException(404, "分类不存在")
    for k in ("name", "description", "resource_types"):
        if k in payload and payload[k] is not None:
            cat[k] = payload[k]
    for k in ("keywords", "exclude_keywords"):
        if k in payload:
            v = payload[k]
            if isinstance(v, str):
                v = [x.strip() for x in v.replace("，", ",").replace("、", ",").split(",") if x.strip()]
            cat[k] = v
    if "min_words" in payload:
        cat["min_words"] = max(0, int(payload["min_words"] or 0))
    store.save_categories(data)
    return {"ok": True, "category": cat}


@app.delete("/api/categories/{cid}")
def api_category_delete(cid: str):
    data = store.load_categories()
    cat = _find(data["categories"], cid)
    if not cat:
        raise HTTPException(404, "分类不存在")
    if cat["name"] == "其他":
        raise HTTPException(400, "兜底分类「其他」不可删除")
    data["categories"] = [c for c in data["categories"] if c["id"] != cid]
    store.save_categories(data)
    return {"ok": True}


@app.put("/api/categories/standard")
def api_standard_update(payload: dict = Body(...)):
    data = store.load_categories()
    std = data["standard"]
    for k in ("target_resource_types", "min_words", "relevance_threshold", "auto_translate", "notes"):
        if k in payload:
            std[k] = payload[k]
    store.save_categories(data)
    return {"ok": True, "standard": data["standard"]}


@app.post("/api/categories/generate")
def api_categories_generate(payload: dict = Body(...)):
    prompt = str(payload.get("prompt", "")).strip()
    if not prompt:
        raise HTTPException(400, "请描述你关注的领域和采集要求")
    try:
        result = classifier.generate_criteria(prompt)
        return {"ok": True, **result}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"生成失败: {str(e)[:300]}")


@app.post("/api/categories/apply")
def api_categories_apply(payload: dict = Body(...)):
    cats = payload.get("categories")
    if not isinstance(cats, list) or not cats:
        raise HTTPException(400, "没有可应用的分类标准")
    clean = []
    for c in cats:
        if not isinstance(c, dict) or not str(c.get("name", "")).strip():
            continue
        clean.append({
            "id": c.get("id") or store.new_id("cat_"), "name": str(c["name"]).strip()[:16],
            "description": str(c.get("description", ""))[:300],
            "keywords": c.get("keywords") or [], "exclude_keywords": c.get("exclude_keywords") or [],
            "resource_types": c.get("resource_types") or ["文本", "图片"], "min_words": int(c.get("min_words") or 0),
        })
    data = {"categories": clean, "standard": payload.get("standard") or store.load_categories()["standard"]}
    store.save_categories(data)
    return {"ok": True, "count": len(clean)}


# ---------------------------------------------------------------------------
#  library / files
# ---------------------------------------------------------------------------

@app.get("/api/library")
def api_library():
    return pipeline.library_scan()


@app.get("/api/file-types")
def api_file_types(
    type: str = Query(""),
    variant: str = Query(""),
    date: str = Query(""),
    q: str = Query(""),
    limit: int = Query(300),
    offset: int = Query(0),
):
    try:
        return file_classifier.scan(type_key=type, variant=variant, date=date, q=q, limit=limit, offset=offset)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"文件分类失败: {e}") from e


@app.post("/api/library/cleanup")
def api_library_cleanup():
    try:
        return {"ok": True, **pipeline.cleanup_output_artifacts()}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"清理失败: {str(e)[:200]}")


@app.post("/api/library/cleanup-silent-videos")
def api_library_cleanup_silent_videos():
    try:
        return {"ok": True, **pipeline.quarantine_silent_videos()}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"清理无声视频失败: {str(e)[:200]}")


@app.get("/api/topic/{date_str}/{topic}")
def api_topic(date_str: str, topic: str):
    try:
        return pipeline.topic_detail(date_str, topic)
    except FileNotFoundError:
        raise HTTPException(404, "主题不存在")


@app.post("/api/topic/{date_str}/{topic}/translate")
def api_topic_translate(date_str: str, topic: str):
    tid = pipeline.trigger_translate_topic(date_str, topic)
    return {"ok": True, "task_id": tid}


@app.post("/api/topic/{date_str}/{topic}/reclassify")
def api_topic_reclassify(date_str: str, topic: str):
    try:
        meta = pipeline.reclassify_topic(date_str, topic)
        return {"ok": True, "meta": meta}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)[:200])


@app.get("/api/file")
def api_file(path: str = Query(...)):
    p = _safe_out_path(path)
    ext = p.suffix.lower()
    stat = p.stat()
    if ext in TEXT_EXTS:
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"读取失败: {e}")
        truncated = len(content) > 200_000
        return {"kind": "text", "name": p.name, "size": stat.st_size, "ext": ext,
                "content": content[:200_000], "truncated": truncated, "raw_url": f"/api/raw?path={_q(path)}"}
    kind = "image" if ext in IMAGE_EXTS else ("pdf" if ext == ".pdf" else ("video" if ext in (".mp4", ".webm", ".mov", ".mkv") else ("audio" if ext in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac") else ("word" if ext in (".docx", ".doc") else "binary"))))
    return {"kind": kind, "name": p.name, "size": stat.st_size, "ext": ext, "raw_url": f"/api/raw?path={_q(path)}"}


def _q(path: str) -> str:
    from urllib.parse import quote
    return quote(path, safe="")


@app.get("/api/raw")
def api_raw(path: str = Query(...), download: int = 0):
    p = _safe_out_path(path)
    media, _ = mimetypes.guess_type(str(p))
    headers = {}
    if download:
        from urllib.parse import quote
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(p.name)}"
    return FileResponse(str(p), media_type=media or "application/octet-stream", headers=headers)


@app.post("/api/reveal")
def api_reveal(payload: dict = Body(...)):
    raw = str(payload.get("path", "")).strip()
    target = Path(raw)
    if not target.is_absolute():
        candidate = (paths.OUTPUT_DIR / raw.replace("\\", "/")).resolve()
        if candidate.exists():
            target = candidate
        else:
            target = (paths.ROOT / raw).resolve()
    if not target.exists():
        raise HTTPException(404, "路径不存在")
    try:
        if os.name == "nt":
            if target.is_dir():
                subprocess.Popen(["explorer", str(target)])
            else:
                subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            webbrowser.open(target.as_uri())
        return {"ok": True, "path": str(target)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"打开文件夹失败: {e}")


@app.post("/api/open-file")
def api_open_file(payload: dict = Body(...)):
    """用系统默认程序打开输出目录内的文件（例如用本机 Word 打开 正文.docx）。"""
    p = _safe_out_path(str(payload.get("path", "")).strip())
    if not p.exists():
        raise HTTPException(404, "文件不存在")
    try:
        if os.name == "nt":
            os.startfile(str(p))  # noqa: S606
        else:
            webbrowser.open(p.as_uri())
        return {"ok": True, "path": str(p)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"打开文件失败: {e}")


@app.post("/api/open-url")
def api_open_url(payload: dict = Body(...)):
    url = str(payload.get("url", "")).strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "无效链接")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return {"ok": True}


# ---------------------------------------------------------------------------
#  settings / engines
# ---------------------------------------------------------------------------

@app.get("/api/settings")
def api_settings_get():
    return {"settings": _masked_settings(), "paths": {"root": str(paths.ROOT), "output": str(paths.OUTPUT_DIR), "data": str(paths.DATA_DIR), "archivebox": str(paths.ARCHIVEBOX_DIR), "lingua": str(paths.ROOT / "engines" / "argos"), "argos": str(paths.ROOT / "engines" / "argos")}}


@app.put("/api/settings")
def api_settings_put(payload: dict = Body(...)):
    current = store.load_settings()
    incoming = payload.get("settings", payload) or {}
    # keep existing api_key when the masked/empty value is submitted
    llm_in = incoming.get("llm") or {}
    if not llm_in.get("api_key") or "•" in str(llm_in.get("api_key", "")):
        if "api_key" in llm_in:
            llm_in["api_key"] = current["llm"].get("api_key", "")
    new = store.deep_merge(current, incoming)
    store.save_settings(new)
    return {"ok": True, "settings": _masked_settings()}


@app.post("/api/settings/test-llm")
def api_test_llm():
    return llm.test_connection()


@app.post("/api/settings/test-translate")
def api_test_translate():
    return translator.test_engine()


@app.get("/api/engines")
def api_engines():
    try:
        abx = archiver.test_engine()
    except Exception as e:  # noqa: BLE001
        abx = {"ok": False, "error": str(e)}
    tr_info = translator.engine_info()
    return {
        "scrapling": {"ok": True, "version": _scrapling_version()},
        "archivebox": abx,
        "lingua": {"ok": bool(tr_info.get("ok")), "version": tr_info.get("version", ""),
                   "models": tr_info.get("models", []), "pairs": tr_info.get("pairs", []),
                   "engine": tr_info.get("engine", "")},
        "videotrans": video_translate.engine_info(),
        "llm": {"configured": llm.is_configured(), "model": store.load_settings()["llm"].get("model", "")},
    }


@app.post("/api/engines/test")
def api_engine_test(payload: dict = Body(...)):
    engine = str(payload.get("engine", "")).lower()
    t0 = time.time()
    if engine == "scrapling":
        try:
            r = scraper.fetch_page("https://example.com", mode="http", timeout=15)
            return {"ok": bool(r.get("ok")), "detail": f"HTTP {r.get('status')}，{len(r.get('html', ''))} 字节，{r.get('elapsed', 0)}s"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": str(e)[:200]}
    if engine == "archivebox":
        try:
            r = archiver.test_engine()
            return {"ok": bool(r.get("ok")), "detail": f"ArchiveBox {r.get('archivebox')} · abx-dl={r.get('abx_dl')} · wget={r.get('wget')} · 已初始化={r.get('collection', {}).get('initialized')}"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": str(e)[:200]}
    if engine == "lingua":
        try:
            r = translator.test_engine()
            if r.get("ok"):
                return {"ok": True, "detail": f"离线翻译测试通过 · Argos v{r.get('version')} · {r.get('elapsed')}s · {r.get('reply')}"}
            return {"ok": False, "detail": str(r.get("error"))[:200]}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": str(e)[:200]}
    if engine == "llm":
        r = llm.test_connection()
        return {"ok": bool(r.get("ok")), "detail": (f"模型回复: {r.get('reply')} ({r.get('ms')}ms)" if r.get("ok") else str(r.get("error"))[:200])}
    if engine == "videotrans":
        r = video_translate.test_engine()
        return r
    raise HTTPException(400, "未知引擎")


# ---------------------------------------------------------------------------
#  pyVideoTrans 视频翻译 / 音色学习
# ---------------------------------------------------------------------------

@app.get("/api/voice-profiles")
def api_voice_profiles():
    return {"ok": True, "engine": voice_learn.engine_status(), "profiles": voice_learn.list_profiles()}


@app.post("/api/voice-profiles/learn")
async def api_voice_learn(
    request: Request,
    filename: str = Query(""),
    name: str = Query(""),
    sample_text: str = Query(""),
    language: str = Query("auto"),
    start_sec: float = Query(0),
):
    if not filename.strip():
        raise HTTPException(400, "请提供音频文件名")
    try:
        token, safe_name, dest = voice_learn.new_upload_path(filename)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"无法创建上传目录: {e}")
    ext = Path(safe_name).suffix.lower()
    if ext not in voice_learn.ALLOWED_AUDIO_EXTS:
        raise HTTPException(400, f"不支持的文件类型：{ext or '无扩展名'}（支持 WAV/MP3/M4A/FLAC/OGG 及常见视频）")
    total = 0
    max_bytes = 512 * 1024 * 1024
    try:
        with open(dest, "wb") as f:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(413, "音频文件超过 512MB 上限，请截取 3–10 秒人声后再上传")
                f.write(chunk)
        if total == 0:
            raise HTTPException(400, "上传文件为空")
        profile = await run_in_threadpool(voice_learn.learn_from_file, dest, name, sample_text, language, start_sec)
        return {"ok": True, "profile": profile}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)[:500])
    finally:
        try:
            if dest.exists():
                dest.unlink(missing_ok=True)
            if dest.parent.exists():
                dest.parent.rmdir()
        except Exception:
            pass


@app.post("/api/voice-profiles/learn-local")
async def api_voice_learn_local(payload: dict = Body(...)):
    raw_path = str(payload.get("path") or "").strip().strip('"')
    if not raw_path:
        raise HTTPException(400, "请填写本机音频/视频文件完整路径")
    src = Path(raw_path).expanduser()
    if not src.exists() or not src.is_file():
        raise HTTPException(400, f"文件不存在：{raw_path}")
    try:
        profile = await run_in_threadpool(
            voice_learn.learn_from_file, src,
            str(payload.get("name") or ""), str(payload.get("sample_text") or ""), str(payload.get("language") or "auto"),
            float(payload.get("start_sec") or 0),
        )
        return {"ok": True, "profile": profile}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)[:500])


@app.delete("/api/voice-profiles/{pid}")
def api_voice_profile_delete(pid: str):
    try:
        ok = voice_learn.delete_profile(pid)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)[:200])
    if not ok:
        raise HTTPException(404, "音色不存在")
    return {"ok": True}


@app.post("/api/voice-profiles/{pid}/preview")
async def api_voice_profile_preview(pid: str):
    try:
        return await run_in_threadpool(voice_learn.generate_preview, pid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:500])


@app.get("/api/video/info")
def api_video_info():
    return video_translate.engine_info()


@app.get("/api/video/jobs")
def api_video_jobs(limit: int = 50):
    load = video_translate.load_jobs()
    return {"jobs": video_translate.list_jobs(include_logs=False)[: max(1, min(200, limit))]}


@app.get("/api/video/jobs/{jid}")
def api_video_job(jid: str):
    job = video_translate.get_job(jid, include_logs=True)
    if not job:
        raise HTTPException(404, "视频翻译任务不存在")
    return job


@app.post("/api/video/run")
async def api_video_run(
    request: Request,
    filename: str = Query(""),
    source_lang: str = Query("en"),
    target_lang: str = Query("zh-cn"),
    model_name: str = Query("tiny"),
    translate_type: int = Query(0),
    voice_role: str = Query("__clone__"),
    subtitle_type: int = Query(1),
    trim_start: float = Query(0),
    trim_end: float = Query(0),
    clip_only: int = Query(0),
):
    if not filename.strip():
        raise HTTPException(400, "请提供视频文件名")
    try:
        jid, safe_name, dest = video_translate.new_upload_path(filename)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"无法创建上传任务: {e}")
    ext = Path(safe_name).suffix.lower()
    if ext not in video_translate.ALLOWED_INPUT_EXTS:
        raise HTTPException(400, f"不支持的文件类型：{ext or '无扩展名'}（支持常见视频/音频）")
    total = 0
    max_bytes = 4 * 1024 * 1024 * 1024
    try:
        with open(dest, "wb") as f:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(413, "文件超过 4GB 上限")
                f.write(chunk)
        if total == 0:
            raise HTTPException(400, "上传文件为空")
        job = video_translate.enqueue_job(
            jid, safe_name, dest,
            {"source_lang": source_lang, "target_lang": target_lang, "model_name": model_name,
             "translate_type": translate_type, "voice_role": voice_role, "subtitle_type": subtitle_type,
             "trim_start": trim_start, "trim_end": trim_end, "clip_only": clip_only},
            upload_mode="upload",
        )
        return {"ok": True, "job": job}
    except HTTPException:
        try:
            dest.unlink(missing_ok=True)
            dest.parent.rmdir()
        except Exception:
            pass
        raise
    except Exception as e:  # noqa: BLE001
        try:
            dest.unlink(missing_ok=True)
            dest.parent.rmdir()
        except Exception:
            pass
        raise HTTPException(400, f"提交视频翻译任务失败: {e}")


@app.post("/api/video/run-local")
def api_video_run_local(payload: dict = Body(...)):
    raw_path = str(payload.get("path") or "").strip().strip('"')
    if not raw_path:
        raise HTTPException(400, "请填写本机视频文件的完整路径")
    src = Path(raw_path).expanduser()
    if not src.exists() or not src.is_file():
        raise HTTPException(400, f"文件不存在：{raw_path}")
    safe_name = video_translate._safe_filename(src.name)
    jid = "vt_" + time.strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(3).hex()
    try:
        job = video_translate.enqueue_job(
            jid, safe_name, src,
            {"source_lang": payload.get("source_lang", "en"), "target_lang": payload.get("target_lang", "zh-cn"),
             "model_name": payload.get("model_name", "tiny"), "translate_type": payload.get("translate_type", 0),
             "voice_role": payload.get("voice_role", "__clone__"), "subtitle_type": payload.get("subtitle_type", 1),
             "trim_start": payload.get("trim_start", 0), "trim_end": payload.get("trim_end", 0),
             "clip_only": payload.get("clip_only", 0)},
            upload_mode="local",
        )
        return {"ok": True, "job": job}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))


@app.post("/api/video/jobs/{jid}/cancel")
def api_video_cancel(jid: str):
    ok = video_translate.cancel_job(jid)
    if not ok:
        raise HTTPException(400, "任务不存在或已结束")
    return {"ok": True}


@app.delete("/api/video/jobs/{jid}")
def api_video_delete(jid: str):
    try:
        ok = video_translate.delete_job(jid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not ok:
        raise HTTPException(404, "视频翻译任务不存在")
    return {"ok": True}


@app.get("/api/archivebox/info")
def api_archivebox_info():
    return archiver.collection_info()


@app.post("/api/archivebox/test")
def api_archivebox_test():
    return archiver.test_engine()


if __name__ == "__main__":
    import threading
    import uvicorn
    port = int(os.environ.get("HOTVAULT_PORT", "18765"))
    if os.environ.get("HOTVAULT_OPEN", "1") != "0":
        threading.Timer(2.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}/")).start()
    print(f"[HotVault] 控制台地址: http://127.0.0.1:{port}/  （关闭窗口或按 Ctrl+C 停止）", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")