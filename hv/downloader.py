from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import extractor, paths, store

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

DIRECT_MEDIA_EXTS = {
    ".mp4", ".webm", ".mov", ".mkv", ".avi", ".flv", ".m4v",
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".wma",
}
MANIFEST_EXTS = {".m3u8", ".mpd", ".ism"}
DEFAULT_EXT = {"视频": ".mp4", "音频": ".mp3", "PDF": ".pdf", "Word": ".docx", "Excel": ".xlsx", "PPT": ".pptx", "字幕": ".srt", "图片": ".jpg", "文本": ".txt"}


def _crawl_cfg() -> dict:
    try:
        return store.load_settings().get("crawl", {}) or {}
    except Exception:
        return {}


def _url_path_lower(url: str) -> str:
    try:
        return urlparse(url).path.lower()
    except Exception:
        return ""


def _ext_of(url: str) -> str:
    path = _url_path_lower(url)
    name = path.rsplit("/", 1)[-1] if path else ""
    return ("." + name.rsplit(".", 1)[-1]) if "." in name else ""


def _unique_dest(dest_dir: Path, filename: str) -> Path:
    p = dest_dir / filename
    if not p.exists():
        return p
    stem, suf = p.stem, p.suffix
    for i in range(1, 1000):
        q = dest_dir / f"{stem}_{i}{suf}"
        if not q.exists():
            return q
    return dest_dir / f"{stem}_{int(time.time())}{suf}"


# ---------------------------------------------------------------------------
#  cookies (Netscape cookies.txt, exportable by "Get cookies.txt LOCALLY")
# ---------------------------------------------------------------------------

def cookie_file_path() -> Path | None:
    raw = str(_crawl_cfg().get("cookies_file") or "").strip()
    cand = Path(raw) if raw else (paths.DATA_DIR / "cookies" / "cookies.txt")
    if not cand.is_absolute():
        cand = paths.ROOT / cand
    try:
        return cand if cand.is_file() else None
    except Exception:
        return None


def parse_netscape_cookies(path: Path | str | None) -> list[dict]:
    if not path:
        return []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []
    out: list[dict] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        http_only = False
        if line.startswith("#HttpOnly_"):
            http_only = True
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, cpath, secure, expiry, name, value = parts[:7]
        try:
            exp = int(float(expiry)) if expiry and expiry != "0" else -1
        except Exception:
            exp = -1
        out.append({
            "domain": domain,
            "path": cpath or "/",
            "secure": str(secure).upper() == "TRUE",
            "expires": exp,
            "name": name,
            "value": value,
            "httpOnly": http_only,
        })
    return out


def _domain_match(host: str, domain: str) -> bool:
    host = (host or "").lower()
    dom = (domain or "").lstrip(".").lower()
    if not host or not dom:
        return False
    return host == dom or host.endswith("." + dom)


def cookies_for_url(url: str, cookie_file: Path | None = None) -> dict[str, str]:
    """Return name -> value cookies from cookies.txt that match the URL host/path."""
    cf = cookie_file or cookie_file_path()
    if not cf:
        return {}
    p = urlparse(url)
    host = p.hostname or ""
    req_path = p.path or "/"
    jar: dict[str, str] = {}
    for c in parse_netscape_cookies(cf):
        if not _domain_match(host, c["domain"]):
            continue
        if c["secure"] and p.scheme != "https":
            continue
        cpath = c.get("path") or "/"
        if cpath != "/" and not req_path.startswith(cpath):
            continue
        jar[c["name"]] = c["value"]
    return jar


def playwright_cookies_for_url(url: str) -> list[dict]:
    cf = cookie_file_path()
    if not cf:
        return []
    out = []
    for c in parse_netscape_cookies(cf):
        item = {
            "name": c["name"],
            "value": c["value"],
            "domain": c["domain"],
            "path": c["path"] or "/",
            "secure": bool(c["secure"]),
            "httpOnly": bool(c.get("httpOnly")),
        }
        if c.get("expires", -1) and c["expires"] > 0:
            item["expires"] = float(c["expires"])
        out.append(item)
    return out


# ---------------------------------------------------------------------------
#  direct streaming download (curl_cffi browser TLS fingerprint -> requests)
# ---------------------------------------------------------------------------

def _http_download_direct(url: str, dest: Path, kind: str, headers: dict, timeout: int, max_mb: int) -> dict:
    cookies = cookies_for_url(url)
    max_bytes = max_mb * 1024 * 1024
    last_err = ""
    clients: list[tuple[str, object]] = []
    try:
        from curl_cffi import requests as cffi_requests  # type: ignore
        clients.append(("curl_cffi", cffi_requests))
    except Exception:
        pass
    clients.append(("requests", requests))

    for engine, mod in clients:
        resp = None
        try:
            kwargs = dict(headers=headers, stream=True, timeout=timeout, allow_redirects=True)
            if cookies:
                kwargs["cookies"] = cookies
            if engine == "curl_cffi":
                kwargs["impersonate"] = "chrome"
            resp = mod.get(url, **kwargs)
            status = int(getattr(resp, "status_code", 0) or 0)
            if status >= 400:
                if status in (401, 403, 451):
                    last_err = f"HTTP {status}（可能需要登录 Cookie，或临时签名链接已过期）"
                else:
                    last_err = f"HTTP {status}"
                continue
            hdrs = getattr(resp, "headers", {}) or {}
            ctype = str(hdrs.get("content-type") or "").lower()
            ext = _ext_of(url)
            if ctype.startswith("text/html") and kind not in ("文本", "字幕") and ext not in (".html", ".htm"):
                last_err = "返回的是网页而不是文件（可能需要登录/验证码，或链接已过期）"
                continue
            cl = 0
            try:
                cl = int(hdrs.get("content-length") or 0)
            except Exception:
                cl = 0
            if cl and cl > max_bytes:
                last_err = f"超过 {max_mb}MB 限制"
                return {"ok": False, "error": last_err, "engine": engine}
            total = 0
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        f.close()
                        try:
                            dest.unlink(missing_ok=True)
                        except Exception:
                            pass
                        return {"ok": False, "error": f"超过 {max_mb}MB 限制", "engine": engine}
                    f.write(chunk)
            if total == 0:
                try:
                    dest.unlink(missing_ok=True)
                except Exception:
                    pass
                last_err = "空文件"
                continue
            return {"ok": True, "name": dest.name, "size": total, "engine": engine}
        except Exception as e:  # noqa: BLE001
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass
            last_err = f"{type(e).__name__}: {str(e)[:120]}"
        finally:
            try:
                if resp is not None:
                    resp.close()
            except Exception:
                pass
    return {"ok": False, "error": last_err or "下载失败", "engine": "direct"}


# ---------------------------------------------------------------------------
#  yt-dlp (HLS / DASH / signed URLs / thousands of sites / cookies)
# ---------------------------------------------------------------------------

class _YtdlpLogger:
    def __init__(self):
        self.errors: list[str] = []

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        self.errors.append(str(msg))


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text or "")


def _friendly_ytdlp_error(msg: str) -> str:
    raw = _strip_ansi(msg or "").replace("ERROR: ", "").strip()
    low = raw.lower()
    if "drm" in low:
        return "受 DRM 加密保护（版权限制），无法下载"
    if "captcha" in low:
        return "需要验证码，请在浏览器中人工验证后导出 Cookie 再试"
    if any(k in low for k in ("sign in", "login required", "private video", "members-only", "authentication", "cookies are needed")):
        return "需要登录 Cookie（请在浏览器登录后导出 cookies.txt 放到 data/cookies）"
    if "geo" in low and ("block" in low or "restrict" in low):
        return "地区限制，当前网络无法访问该资源"
    if "unsupported url" in low:
        return "yt-dlp 不支持该链接（可能需要浏览器嗅探或提供直链）"
    if "http error 403" in low or "403 forbidden" in low:
        return "HTTP 403（临时签名链接可能已过期，或需要 Cookie/Referer）"
    if "requested format is not available" in low:
        return "没有可用的下载格式（可能需要登录 Cookie 或更高权限）"
    return "yt-dlp 失败: " + raw[:180]


def _media_tool(name: str) -> str:
    """定位 ffmpeg / ffprobe（系统 PATH 或 imageio-ffmpeg 附带目录）。"""
    p = shutil.which(name)
    if p:
        return p
    try:
        import imageio_ffmpeg  # type: ignore
        ff = Path(imageio_ffmpeg.get_ffmpeg_exe())
        cand = ff.parent / (name + (".exe" if os.name == "nt" else ""))
        if cand.exists():
            return str(cand)
        if name == "ffmpeg" and ff.exists():
            return str(ff)
    except Exception:
        pass
    return ""


def probe_video_audio(path: Path | str) -> dict:
    """检测视频是否包含音轨以及音轨是否真的有声（不是完全静音）。

    返回: {"ok": True/False, "has_audio": bool, "audible": bool, "mean_db": float|None,
           "max_db": float|None, "reason": str, "unknown": bool}
    """
    p = Path(path)
    out = {"ok": False, "has_audio": False, "audible": False, "mean_db": None, "max_db": None, "reason": "", "unknown": False}
    if not p.is_file():
        out["reason"] = "文件不存在"
        return out
    ffprobe = _media_tool("ffprobe")
    if not ffprobe:
        out.update({"ok": True, "has_audio": True, "audible": True, "unknown": True, "reason": "未找到 ffprobe，跳过音轨检测"})
        return out
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        pr = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(p)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=flags,
        )
    except Exception as e:  # noqa: BLE001
        out.update({"ok": True, "has_audio": True, "audible": True, "unknown": True, "reason": f"ffprobe 失败: {str(e)[:80]}"})
        return out
    if "audio" not in (pr.stdout or "").lower():
        out["reason"] = "没有音轨"
        return out
    out["has_audio"] = True
    ffmpeg = _media_tool("ffmpeg")
    if not ffmpeg:
        out.update({"ok": True, "audible": True, "unknown": True, "reason": "未找到 ffmpeg，无法检测响度"})
        return out
    try:
        vr = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-i", str(p), "-vn", "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, creationflags=flags,
        )
        text = (vr.stderr or "") + "\n" + (vr.stdout or "")
    except Exception as e:  # noqa: BLE001
        out.update({"ok": True, "audible": True, "unknown": True, "reason": f"ffmpeg 检测失败: {str(e)[:80]}"})
        return out
    mm = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", text)
    mx = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", text)
    if mm:
        try:
            out["mean_db"] = float(mm.group(1))
        except Exception:
            pass
    if mx:
        try:
            out["max_db"] = float(mx.group(1))
        except Exception:
            pass
    if out["max_db"] is None and out["mean_db"] is None:
        out.update({"ok": True, "audible": True, "unknown": True, "reason": "未解析到音量信息"})
        return out
    # 最大音量低于 -55 dB（或平均低于 -60 dB）视为完全静音
    max_db = out["max_db"] if out["max_db"] is not None else out["mean_db"]
    mean_db = out["mean_db"] if out["mean_db"] is not None else out["max_db"]
    if max_db <= -55.0 or mean_db <= -60.0:
        out["audible"] = False
        out["ok"] = False
        out["reason"] = "音轨完全静音"
        return out
    out["audible"] = True
    out["ok"] = True
    return out


def _reject_silent_video(path: Path, kind: str) -> dict | None:
    """视频下载完成后校验音轨；无声视频删除文件并返回跳过结果。"""
    if kind != "视频":
        return None
    info = probe_video_audio(path)
    if info.get("unknown"):
        return None
    if info.get("audible"):
        return None
    reason = "没有音轨" if not info.get("has_audio") else "音轨完全静音"
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass
    return {
        "ok": False,
        "skipped": True,
        "name": path.name,
        "error": f"视频没有声音（{reason}），已跳过下载",
        "engine": "audio-check",
    }


def _ytdlp_options(dest_dir: Path, kind: str, referer: str, max_mb: int, timeout: int) -> dict:
    opts = {
        "outtmpl": {"default": str(dest_dir / "%(title).80s [%(id)s].%(ext)s")},
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "windowsfilenames": True,
        "trim_file_name": 100,
        "socket_timeout": max(15, int(timeout)),
        "retries": 2,
        "fragment_retries": 2,
        "concurrent_fragment_downloads": 4,
        "max_filesize": max_mb * 1024 * 1024,
        "http_headers": {
            "User-Agent": UA,
            "Referer": referer or "",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
        "format": "bestaudio/best" if kind == "音频" else "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b",
        "overwrites": False,
    }
    try:
        ff = _media_tool("ffmpeg")
        if ff:
            opts["ffmpeg_location"] = ff
        else:
            import imageio_ffmpeg  # type: ignore
            ff2 = imageio_ffmpeg.get_ffmpeg_exe()
            if ff2 and Path(ff2).exists():
                opts["ffmpeg_location"] = str(Path(ff2).parent)
    except Exception:
        pass
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget  # type: ignore
        opts["impersonate"] = ImpersonateTarget("chrome")
    except Exception:
        pass
    cf = cookie_file_path()
    if cf:
        opts["cookiefile"] = str(cf)
    else:
        browser = str(_crawl_cfg().get("cookies_from_browser") or "").strip().lower()
        if browser in {"chrome", "edge", "firefox", "brave", "chromium", "opera", "vivaldi", "whale"}:
            opts["cookiesfrombrowser"] = (browser,)
    return opts


def _download_with_ytdlp(url: str, dest_dir: Path, kind: str, referer: str, max_mb: int, timeout: int, overwrite: bool = False) -> dict:
    try:
        import yt_dlp  # type: ignore
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"yt-dlp 未安装: {e}", "engine": "yt-dlp"}
    dest_dir.mkdir(parents=True, exist_ok=True)
    opts = _ytdlp_options(dest_dir, kind, referer, max_mb, timeout)
    opts["overwrites"] = bool(overwrite)
    logger = _YtdlpLogger()
    opts["logger"] = logger
    t0 = time.time()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if isinstance(info, dict) and info.get("_type") in ("playlist", "multi_video"):
                entries = [e for e in (info.get("entries") or []) if e]
                if entries:
                    info = entries[0]
            info = info if isinstance(info, dict) else {}
            if info.get("has_drm") or info.get("_has_drm"):
                # remove any partial file created for this entry
                raise RuntimeError("DRM protected")
            path = ""
            for item in info.get("requested_downloads") or []:
                fp = item.get("filepath") or item.get("_filename") or ""
                if fp:
                    path = fp
                    break
            if not path:
                try:
                    path = ydl.prepare_filename(info)
                except Exception:
                    path = ""
            p = Path(path) if path else None
            if not p or not p.exists():
                # fallback: newest file created after start
                candidates = [f for f in dest_dir.iterdir() if f.is_file() and f.stat().st_mtime >= t0 - 1]
                if candidates:
                    p = max(candidates, key=lambda f: f.stat().st_mtime)
            if not p or not p.exists():
                err = "; ".join(logger.errors)[-300:] if logger.errors else "yt-dlp 未生成输出文件"
                return {"ok": False, "error": _friendly_ytdlp_error(err), "engine": "yt-dlp"}
            size = p.stat().st_size
            if size > max_mb * 1024 * 1024:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
                return {"ok": False, "error": f"超过 {max_mb}MB 限制", "engine": "yt-dlp"}
            if size == 0:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
                return {"ok": False, "error": "空文件", "engine": "yt-dlp"}
            return {"ok": True, "name": p.name, "size": size, "engine": "yt-dlp"}
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if logger.errors:
            msg = logger.errors[-1] or msg
        if "DRM protected" in msg or "drm" in msg.lower():
            return {"ok": False, "error": "受 DRM 加密保护（版权限制），无法下载", "engine": "yt-dlp"}
        return {"ok": False, "error": _friendly_ytdlp_error(msg), "engine": "yt-dlp"}


# ---------------------------------------------------------------------------
#  public entry
# ---------------------------------------------------------------------------

def download_attachment(url: str, dest_dir: Path, kind: str, referer: str, max_mb: int, timeout: int, overwrite: bool = False) -> dict:
    """Download one URL using the best engine for the job.

    - HLS/DASH manifests and media page URLs -> yt-dlp first
    - normal files -> curl_cffi (Chrome TLS fingerprint) then requests
    - direct media failures (403 / HTML login page / expired token) -> yt-dlp retry
    """
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"url": url, "name": "", "kind": kind, "ok": False, "error": "无效链接", "engine": ""}
    kind = kind or extractor.kind_of(url) or "文件"
    ext = _ext_of(url)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    low_url = (url or "").lower()
    direct_cdn = ("mime_type=video" in low_url or "mime_type=audio" in low_url
                  or "tiktokcdn" in low_url or "video/tos/" in low_url)
    ytdlp_first = (ext in MANIFEST_EXTS or (kind in ("视频", "音频") and ext not in DIRECT_MEDIA_EXTS)) and not direct_cdn

    def _ok_result(r: dict, engine: str) -> dict:
        rej = _reject_silent_video(dest_dir / r["name"], kind)
        if rej:
            rej["url"] = url
            return rej
        return {"url": url, "name": r["name"], "kind": kind, "ok": True, "size": r["size"], "engine": r.get("engine", engine)}

    if ytdlp_first:
        r = _download_with_ytdlp(url, dest_dir, kind, referer, max_mb, timeout, overwrite=overwrite)
        if r.get("ok"):
            return _ok_result(r, "yt-dlp")
        return {"url": url, "name": extractor.url_filename(url, fallback="") or (kind + DEFAULT_EXT.get(kind, ".bin")), "kind": kind, "ok": False, "error": r.get("error", "下载失败"), "engine": r.get("engine", "yt-dlp")}

    name = extractor.url_filename(url, fallback="")
    if not name or "." not in name:
        name = (kind or "文件") + DEFAULT_EXT.get(kind, ".bin")
    name = extractor.clean_filename(name)
    existing = dest_dir / name
    dest = existing if (overwrite and existing.exists()) else _unique_dest(dest_dir, name)
    headers = {
        "User-Agent": UA,
        "Referer": referer or url,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    direct = _http_download_direct(url, dest, kind, headers, timeout, max_mb)
    if direct.get("ok"):
        return _ok_result(direct, "direct")

    if kind in ("视频", "音频"):
        r2 = _download_with_ytdlp(url, dest_dir, kind, referer, max_mb, timeout, overwrite=overwrite)
        if r2.get("ok"):
            return _ok_result(r2, "yt-dlp")
        ytdlp_err = r2.get("error", "")
        direct_err = direct.get("error", "下载失败")
        # Prefer yt-dlp's explanation when it is more specific than a bare HTTP failure
        err = ytdlp_err if ytdlp_err and not ytdlp_err.startswith("yt-dlp 失败") else (direct_err or ytdlp_err)
        return {"url": url, "name": name, "kind": kind, "ok": False, "error": err, "engine": r2.get("engine", "yt-dlp")}
    return {"url": url, "name": name, "kind": kind, "ok": False, "error": direct.get("error", "下载失败"), "engine": direct.get("engine", "direct")}