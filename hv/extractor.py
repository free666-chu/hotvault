from __future__ import annotations

import re
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

EXT_KINDS = {
    # video
    ".mp4": "视频", ".webm": "视频", ".mov": "视频", ".mkv": "视频", ".avi": "视频", ".flv": "视频", ".m4v": "视频", ".m3u8": "视频",
    # audio
    ".mp3": "音频", ".wav": "音频", ".m4a": "音频", ".aac": "音频", ".ogg": "音频", ".flac": "音频", ".wma": "音频",
    # documents
    ".pdf": "PDF",
    ".doc": "Word", ".docx": "Word", ".rtf": "Word", ".odt": "Word",
    ".xls": "Excel", ".xlsx": "Excel", ".csv": "Excel", ".tsv": "Excel",
    ".ppt": "PPT", ".pptx": "PPT",
    # subtitles
    ".srt": "字幕", ".vtt": "字幕", ".ass": "字幕", ".ssa": "字幕", ".lrc": "字幕",
    # text
    ".txt": "文本", ".md": "文本", ".json": "文本", ".xml": "文本", ".epub": "文本",
    # images
    ".png": "图片", ".jpg": "图片", ".jpeg": "图片", ".gif": "图片", ".webp": "图片", ".bmp": "图片", ".avif": "图片",
}

TRANSLATABLE_EXTS = {".docx", ".pptx", ".xlsx", ".pdf", ".srt", ".txt", ".md", ".epub", ".csv", ".tsv", ".html", ".htm", ".odt", ".json", ".vtt", ".ass", ".ssa", ".lrc"}
MEDIA_KINDS = {"视频", "音频", "图片"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif"}


def kind_of(name_or_url: str) -> str:
    path = urlparse(name_or_url).path if "://" in name_or_url else name_or_url
    ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path.split("/")[-1] else ""
    return EXT_KINDS.get(ext, "")


def clean_filename(name: str, fallback: str = "file") -> str:
    name = unquote(name or "").strip()
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip(" .")
    if not name:
        name = fallback
    if len(name) > 110:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 100] + "." + ext[:12]) if dot else name[:110]
    return name


def url_filename(url: str, fallback: str = "file") -> str:
    path = unquote(urlparse(url).path)
    base = path.rsplit("/", 1)[-1] if path else ""
    return clean_filename(base, fallback)


def _is_bad_url(url: str) -> bool:
    u = (url or "").strip()
    return (not u) or u.startswith(("data:", "javascript:", "mailto:", "tel:", "blob:", "#"))


_VIDEO_PAGE_RE = re.compile(
    r"(youtube\.com/(watch\?|shorts/|embed/)|youtu\.be/"
    r"|bilibili\.com/(video/|bangumi/play/)|b23\.tv/|player\.bilibili\.com/player\.html"
    r"|(douyin\.com|iesdouyin\.com)/(video|note|share/video)|open\.douyin\.com/player"
    r"|v\.qq\.com/(x/(page|cover)|txp/iframe)"
    r"|iqiyi\.com/v_|youku\.com/v_show/|ixigua\.com/"
    r"|weibo\.com/tv/(show|video)|video\.weibo\.com/"
    r"|xiaohongshu\.com/explore/|xhslink\.com/"
    r"|kuaishou\.com/short-video/"
    r"|(twitter|x)\.com/[^/]+/status/|tiktok\.com/.+/video/"
    r"|vimeo\.com/\d+|dailymotion\.com/video/|twitch\.tv/videos/)",
    re.I,
)


def is_video_page(url: str) -> bool:
    """Heuristic: URL is a video page/embed that yt-dlp can usually extract."""
    return bool(_VIDEO_PAGE_RE.search(url or ""))


def parse_page(html: str, url: str) -> dict:
    soup = BeautifulSoup(html or "", "lxml")
    title = ""
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        title = og["content"].strip()
    if not title:
        t = soup.find("title")
        title = t.get_text(strip=True) if t else ""
    desc = ""
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        m = soup.find("meta", attrs=attrs)
        if m and m.get("content"):
            desc = m["content"].strip()
            break
    published = ""
    for attrs in ({"property": "article:published_time"}, {"name": "publishdate"}, {"itemprop": "datePublished"}):
        m = soup.find("meta", attrs=attrs)
        if m and m.get("content"):
            published = m["content"].strip()
            break
    if not published:
        tm = soup.find("time")
        if tm:
            published = (tm.get("datetime") or tm.get_text(strip=True) or "").strip()

    # ---- links / attachments / images must be collected BEFORE cleaning ----
    links, attach_map, img_map = [], {}, {}
    linked_images = []
    page_is_video = is_video_page(url)
    if page_is_video:
        attach_map.setdefault(url, {"url": url, "kind": "视频", "text": "当前页面视频"})
    video_page_links = 0
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if _is_bad_url(href):
            continue
        full = urljoin(url, href).split("#")[0]
        if not full.startswith(("http://", "https://")):
            continue
        text = " ".join(a.get_text(" ", strip=True).split())
        links.append({"url": full, "text": text[:120]})
        k = kind_of(full)
        if k == "图片":
            linked_images.append(full)
        elif k:
            attach_map.setdefault(full, {"url": full, "kind": k, "text": text[:120]})
        elif not page_is_video and is_video_page(full) and video_page_links < 6 and full not in attach_map:
            video_page_links += 1
            attach_map[full] = {"url": full, "kind": "视频", "text": text[:120] or "视频页面"}
    for tag in soup.find_all(["video", "audio", "source", "track", "embed"]):
        src = tag.get("src") or tag.get("data-src") or ""
        if _is_bad_url(src):
            continue
        full = urljoin(url, src).split("#")[0].split("?")[0] if not src.startswith("http") else src
        k = "字幕" if tag.name == "track" else ("音频" if tag.name == "audio" else "视频")
        if kind_of(full) == "字幕":
            k = "字幕"
        attach_map.setdefault(full, {"url": full, "kind": k, "text": tag.name})
    for iframe in soup.find_all("iframe", src=True):
        src = (iframe.get("src") or "").strip()
        if _is_bad_url(src):
            continue
        full = urljoin(url, src).split("#")[0]
        if full.startswith(("http://", "https://")) and is_video_page(full):
            attach_map.setdefault(full, {"url": full, "kind": "视频", "text": "iframe 视频"})
    for prop in ("og:video", "og:video:url", "og:video:secure_url", "twitter:player"):
        meta = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if meta and meta.get("content"):
            full = urljoin(url, meta["content"].strip())
            if full.startswith(("http://", "https://")):
                attach_map.setdefault(full, {"url": full, "kind": "视频", "text": prop})
    imgs = []
    for img in soup.find_all("img"):
        src = ""
        for attr in ("src", "data-src", "data-original", "data-lazy-src", "data-url"):
            v = img.get(attr)
            if v and not _is_bad_url(v) and not v.startswith("data:"):
                src = v
                break
        if not src and img.get("srcset"):
            src = img["srcset"].split(",")[0].strip().split(" ")[0]
        if not src:
            continue
        full = urljoin(url, src)
        if not full.startswith(("http://", "https://")):
            continue
        src_low = full.lower().split("?")[0]
        if src_low.endswith((".ico", ".svg")):
            continue
        imgs.append(full)
    imgs.extend(linked_images)
    og_img = soup.find("meta", attrs={"property": "og:image"})
    if og_img and og_img.get("content"):
        imgs.insert(0, urljoin(url, og_img["content"]))

    # ---- main text ----
    work = BeautifulSoup(html or "", "lxml")
    for tag in work.find_all(["script", "style", "noscript", "svg", "template", "iframe"]):
        tag.decompose()
    for tag in work.find_all(["nav", "footer", "aside", "form"]):
        tag.decompose()
    best_text = ""
    candidates = []
    for sel in ("article", "main", "[role=main]", "[itemprop=articleBody]"):
        candidates.extend(work.select(sel))
    for tag in work.find_all(["div", "section"]):
        ident = (tag.get("id") or "") + " " + " ".join(tag.get("class") or [])
        if re.search(r"article|content|post|entry|detail|main|text|body|rich_media|zw", ident, re.I):
            candidates.append(tag)
    candidates.append(work.body or work)
    seen = set()
    for c in candidates:
        if id(c) in seen:
            continue
        seen.add(id(c))
        txt = c.get_text("\n", strip=True)
        if len(txt) > len(best_text):
            best_text = txt
    lines = []
    for ln in best_text.splitlines():
        ln = " ".join(ln.split())
        if not ln:
            continue
        if len(ln) <= 2 and lines:
            continue
        lines.append(ln)
    main_text = "\n".join(lines).strip()

    # clean anchors after text extraction
    cleaned = BeautifulSoup(html or "", "lxml")
    for tag in cleaned.find_all(["script", "style", "noscript", "template"]):
        tag.decompose()
    clean_html = str(cleaned)

    return {
        "title": title,
        "description": desc,
        "published_at": published,
        "main_text": main_text,
        "clean_html": clean_html,
        "links": links,
        "attachments": list(attach_map.values()),
        "images": list(dict.fromkeys(imgs)),
    }