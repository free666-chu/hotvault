from __future__ import annotations

import time
import traceback

from . import store


def _resp_to_dict(resp, mode_used: str, elapsed: float, media: list | None = None) -> dict:
    html = getattr(resp, "html_content", None) or getattr(resp, "text", "") or ""
    status = getattr(resp, "status", None)
    try:
        status = int(status) if status is not None else 0
    except Exception:
        status = 0
    final_url = str(getattr(resp, "url", "") or "")
    return {
        "ok": bool(status and 200 <= status < 400 and html),
        "status": status,
        "url": final_url,
        "html": html,
        "mode_used": mode_used,
        "elapsed": round(elapsed, 2),
        "media": media or [],
        "error": "" if status else "empty response",
    }


def _fetch_http(url: str, timeout: float) -> dict:
    from scrapling.fetchers import Fetcher
    t0 = time.time()
    resp = Fetcher.get(url, timeout=timeout)
    return _resp_to_dict(resp, "http", time.time() - t0)


def _media_kind_of(url: str, content_type: str = "") -> str:
    low = (url or "").lower().split("#")[0]
    path = low.split("?", 1)[0]
    if path.endswith((".m3u8", ".mpd")):
        return "视频"
    if path.endswith((".mp4", ".webm", ".mov", ".m4v", ".mkv", ".flv")):
        return "视频"
    if path.endswith((".mp3", ".m4a", ".aac", ".ogg", ".flac", ".wav")):
        return "音频"
    ct = (content_type or "").lower()
    if "mpegurl" in ct or "dash+xml" in ct or ct.startswith("video/"):
        return "视频"
    if ct.startswith("audio/"):
        return "音频"
    return ""


def _media_page_action(page, bucket: list) -> None:
    """Attach response listener, read already loaded resources, then try to start players."""
    def on_response(resp):
        try:
            u = str(resp.url or "")
            if not u.startswith(("http://", "https://")):
                return
            ct = ""
            try:
                ct = str(resp.headers.get("content-type") or "")
            except Exception:
                pass
            kind = _media_kind_of(u, ct)
            if kind:
                bucket.append({"url": u, "kind": kind})
        except Exception:
            pass
    try:
        page.on("response", on_response)
    except Exception:
        pass
    try:
        entries = page.evaluate("() => performance.getEntriesByType('resource').map(e => e.name)") or []
        for u in entries:
            kind = _media_kind_of(str(u))
            if kind:
                bucket.append({"url": str(u), "kind": kind})
    except Exception:
        pass
    try:
        dom = page.evaluate("""() => {
            const out = [];
            document.querySelectorAll('video, audio').forEach(el => {
                const src = el.currentSrc || el.src || '';
                if (src && !src.startsWith('blob:')) out.push(src);
                el.querySelectorAll('source').forEach(s => { if (s.src && !s.src.startsWith('blob:')) out.push(s.src); });
            });
            return out;
        }""") or []
        for u in dom:
            kind = _media_kind_of(str(u))
            if kind:
                bucket.append({"url": str(u), "kind": kind})
    except Exception:
        pass
    try:
        page.evaluate("""() => {
            document.querySelectorAll('video, audio').forEach(el => {
                try { el.muted = true; const p = el.play(); if (p && p.catch) p.catch(() => {}); } catch (e) {}
            });
        }""")
    except Exception:
        pass


def _clean_media(bucket: list) -> list:
    """Deduplicate sniffed streams and prefer master manifests over their child variants."""
    by_url: dict[str, dict] = {}
    for m in bucket or []:
        u = (m or {}).get("url", "")
        if not u or u in by_url:
            continue
        low = u.lower().split("?", 1)[0]
        if low.endswith((".ts", ".m4s", ".aac")) or "/segment" in low:
            continue
        by_url[u] = {"url": u, "kind": m.get("kind") or _media_kind_of(u) or "视频"}
    items = list(by_url.values())
    manifests = [m for m in items if m["url"].lower().split("?", 1)[0].endswith((".m3u8", ".mpd"))]
    direct = [m for m in items if m not in manifests]
    if manifests:
        masters = [m for m in manifests if any(k in m["url"].lower() for k in ("master", "manifest"))]
        picked = masters if masters else sorted(manifests, key=lambda m: len(m["url"]))[:2]
        return picked[:6]
    return direct[:6]


def _fetch_stealth(url: str, timeout: float, headless: bool = True, capture_media: bool = True, wait_ms: int | None = None) -> dict:
    from scrapling.fetchers import StealthyFetcher
    from . import downloader
    if wait_ms is None:
        try:
            wait_ms = int(store.load_settings()["crawl"].get("browser_wait_ms", 1500) or 1500)
        except Exception:
            wait_ms = 1500
    t0 = time.time()
    captured: list = []
    try:
        pw_cookies = downloader.playwright_cookies_for_url(url)
    except Exception:
        pw_cookies = []
    page_action = (lambda page: _media_page_action(page, captured)) if capture_media else None
    kwargs = dict(
        headless=headless,
        network_idle=True,
        timeout=int(timeout * 1000),
        disable_resources=False,
        wait=int(wait_ms),
        page_action=page_action,
    )
    if pw_cookies:
        kwargs["cookies"] = pw_cookies
    try:
        resp = StealthyFetcher.fetch(url, **kwargs)
    except TypeError:
        try:
            resp = StealthyFetcher.fetch(url, headless=headless, wait=int(wait_ms), cookies=pw_cookies or None)
        except TypeError:
            resp = StealthyFetcher.fetch(url, headless=headless)
    return _resp_to_dict(resp, "browser", time.time() - t0, media=_clean_media(captured) if capture_media else [])


def sniff_media(url: str, timeout: float = 25, wait_ms: int = 2500) -> list:
    """Open a page in the stealth browser, trigger players and return captured media URLs."""
    try:
        r = _fetch_stealth(url, timeout, headless=True, capture_media=True, wait_ms=wait_ms)
        return r.get("media") or []
    except Exception:
        return []


def fetch_page(url: str, mode: str = "auto", timeout: float = 25, headless: bool = True) -> dict:
    """Fetch a URL with Scrapling. mode: auto | http | browser."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    mode = (mode or "auto").lower()
    errors = []
    if mode in ("auto", "http"):
        try:
            r = _fetch_http(url, timeout)
            if r["ok"] and len(r["html"]) >= 600:
                return r
            errors.append(f"http: status={r['status']} len={len(r['html'])}")
            if mode == "http" and r["ok"]:
                return r
        except Exception as e:  # noqa: BLE001
            errors.append(f"http: {type(e).__name__}: {e}")
    if mode in ("auto", "browser", "stealth") or (mode == "http" and not errors):
        try:
            r = _fetch_stealth(url, timeout, headless)
            if r["ok"]:
                return r
            errors.append(f"browser: status={r['status']}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"browser: {type(e).__name__}: {e}")
    if mode == "auto" and errors and not any(e.startswith("http: ") and "status=200" in e for e in errors):
        return {"ok": False, "status": 0, "url": url, "html": "", "mode_used": "auto", "elapsed": 0, "error": "; ".join(errors)[:400]}
    return {"ok": False, "status": 0, "url": url, "html": "", "mode_used": mode, "elapsed": 0, "error": "; ".join(errors)[:400] or "fetch failed"}


def quick_fetch_text(url: str, timeout: float = 20, headers: dict | None = None) -> dict:
    """Tiny HTTP GET used for hot-list APIs / RSS (not for HTML pages)."""
    import requests
    h = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Accept": "application/json, text/plain, text/html, application/xml;q=0.9, */*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if headers:
        h.update(headers)
    r = requests.get(url, headers=h, timeout=timeout)
    r.raise_for_status()
    return {"status": r.status_code, "content": r.content, "text": r.text, "url": r.url, "headers": dict(r.headers)}