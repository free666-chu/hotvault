from __future__ import annotations

import html as html_lib
import json
import re
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

try:
    from markdownify import MarkdownConverter, markdownify as _markdownify
except Exception:  # pragma: no cover - 兜底：依赖缺失时退回纯文本
    MarkdownConverter = None
    _markdownify = None


if MarkdownConverter is not None:
    class _RichMarkdownConverter(MarkdownConverter):
        """markdownify 默认会丢掉 <u>/<mark>，这里显式保留为内联 HTML。"""
        def convert_u(self, el, text, parent_tags):
            return f"<u>{text}</u>" if text and text.strip() else (text or "")

        def convert_mark(self, el, text, parent_tags):
            return f"<mark>{text}</mark>" if text and text.strip() else (text or "")
else:  # pragma: no cover
    _RichMarkdownConverter = None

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
    work = _prepare_work(html or "")
    best_node, best_text, stats, best_score = _select_main_content(work)
    quality = {
        "level": "ok", "score": round(float(best_score or 0), 1),
        "link_density": round(float(stats.get("link_density", 0) or 0), 2),
        "reason": "",
    }
    main_text = best_text
    main_md = main_text
    main_html = ""
    if best_node is not None:
        try:
            main_md, main_html = _build_rich_text(html, best_node, soup, url, title, main_text)
            plain = _md_to_plain(main_md)
            if plain:
                main_text = plain
        except Exception:
            main_md, main_html = main_text, ""

    # ---- video pages: use real video metadata/description instead of page shell/footer ----
    video_done = False
    if page_is_video:
        vmeta = _extract_video_metadata(html or "", soup)
        vdesc = (vmeta.get("description") or "").strip() or (desc or "").strip()
        if vdesc or vmeta.get("channel") or vmeta.get("upload_date") or vmeta.get("duration"):
            lines = ["## 视频信息", ""]
            if vmeta.get("channel"):
                lines.append(f"- **频道 / 作者**：{vmeta['channel']}")
            if vmeta.get("upload_date"):
                lines.append(f"- **发布时间**：{vmeta['upload_date']}")
            if vmeta.get("duration"):
                lines.append(f"- **时长**：{vmeta['duration']}")
            if lines[-1] != "":
                lines.append("")
            if vdesc:
                lines += ["## 视频简介", "", vdesc, ""]
            # 若页面里确实抽到了有意义的正文且明显多于简介，再附在简介后面
            if (quality["level"] == "ok" and main_text and len(main_text) > max(180, len(vdesc) + 120)
                    and stats.get("link_density", 1) < 0.35 and stats.get("boiler_ratio", 1) < 0.25
                    and not _looks_like_boilerplate_text(main_text)):
                existing = main_md.strip()
                if existing and _normalize_for_boiler(vdesc)[:80] not in _normalize_for_boiler(existing):
                    lines += ["## 页面正文", "", existing]
            main_md = "\n".join(lines).strip() + "\n"
            main_text = _md_to_plain(main_md)
            main_html = _synthetic_main_html(title, main_md, url)
            quality = {"level": "video", "score": round(float(best_score or 0), 1),
                       "link_density": round(float(stats.get("link_density", 0) or 0), 2),
                       "reason": "视频页面，已提取真实视频标题/频道/简介元数据"}
            video_done = True
    if not video_done and (_is_low_quality(stats) or not main_text):
        # 页面没有可读正文（封面/导航/页脚/登录墙/纯 JS 壳），不要拿页脚菜单冒充正文
        desc_clean = " ".join((desc or "").split()).strip()
        if len(desc_clean) >= 30 and not _looks_like_boilerplate_text(desc_clean):
            main_text = desc_clean
            main_md = "> 页面摘要（原页面正文由脚本动态渲染或未能抽取，以下为页面描述）\n\n" + desc_clean
            main_html = _synthetic_main_html(title, main_md, url)
            quality = {"level": "summary", "score": round(float(best_score or 0), 1),
                       "link_density": round(float(stats.get("link_density", 0) or 0), 2),
                       "reason": "未抽取到有效正文，仅保留页面摘要"}
        else:
            main_text = ""
            main_md = ""
            main_html = _synthetic_main_html(title, "", url, empty_note="未抽取到有效正文：该页面可能是导航页、登录墙或由 JavaScript 动态渲染，已保留原网页快照。")
            quality = {"level": "low", "score": round(float(best_score or 0), 1),
                       "link_density": round(float(stats.get("link_density", 0) or 0), 2),
                       "reason": "未抽取到有效正文（可能是导航页、登录墙或纯脚本渲染页面）"}

    if not main_html:
        safe_text = html_lib.escape(main_text).replace("\n", "<br>")
        main_html = ("<!doctype html>\n<html lang=\"zh-CN\">\n<head><meta charset=\"utf-8\">"
                     f"<title>{html_lib.escape(title)}</title></head>\n<body><article>{safe_text}</article></body>\n</html>")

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
        "main_md": main_md,
        "main_html": main_html,
        "clean_html": clean_html,
        "links": links,
        "attachments": list(attach_map.values()),
        "images": list(dict.fromkeys(imgs)),
        "quality": quality,
    }


# ---------------------------------------------------------------------------
#  meaningful main-content extraction
# ---------------------------------------------------------------------------

_JUNK_TAGS = (
    "script", "style", "noscript", "svg", "template", "iframe", "canvas", "object", "embed",
    "button", "input", "select", "textarea", "dialog",
    "video", "audio", "source", "track", "picture",
)
_JUNK_ROLES = {
    "navigation", "banner", "contentinfo", "complementary", "menu", "menubar", "search",
    "dialog", "alertdialog", "toolbar",
}
_JUNK_IDENT_RE = re.compile(
    r"(?:^|[^a-z0-9])(cookie|cookies|consent|gdpr|breadcrumbs?|navbar|nav[-_]?bar|site[-_]?nav|"
    r"main[-_]?nav|top[-_]?nav|site[-_]?header|global[-_]?header|site[-_]?footer|global[-_]?footer|"
    r"sidebar|share[-_]?bar|social[-_]?share|advert(?:isement)?|ads?[-_]?banner|promo[-_]?banner|"
    r"newsletter|subscribe[-_]?box|login[-_]?modal|signup[-_]?modal|popup|masthead)(?:[^a-z0-9]|$)",
    re.I,
)
_BOILERPLATE_LINES_RAW = [
    "Terms", "Privacy", "More", "About", "Press", "Copyright", "Contact us", "Creators",
    "Advertise", "Developers", "Policy & Safety", "How YouTube works", "Test new features",
    "NFL Sunday Ticket", "Sign in", "Log in", "Home", "Menu", "Search", "Share", "Subscribe",
    "Follow us", "Terms of Service", "Privacy Policy", "Cookie Policy", "Community Guidelines",
    "术语", "隐私", "更多", "关于", "新闻", "版权", "联系我们", "创建者", "广告", "开发者",
    "政策与安全", "YouTube的操作方式", "测试新特性", "NFL 星期天票单", "服务条款", "免责声明",
    "登录", "注册", "首页", "菜单", "搜索", "分享", "收藏", "点赞", "关注",
]


def _normalize_for_boiler(s: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", (s or "").lower()).strip()


_BOILERPLATE_LINES = {_normalize_for_boiler(x) for x in _BOILERPLATE_LINES_RAW}
_BOILERPLATE_WORDS = {w for x in _BOILERPLATE_LINES_RAW for w in _normalize_for_boiler(x).split()}


def _looks_like_boilerplate_text(text: str) -> bool:
    norm = _normalize_for_boiler(text)
    if not norm:
        return True
    if norm in _BOILERPLATE_LINES:
        return True
    words = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", norm)
    if not words:
        return True
    if len(words) <= 20:
        hits = sum(1 for w in words if w in _BOILERPLATE_WORDS or w in {x.replace(" ", "") for x in _BOILERPLATE_LINES})
        if hits / len(words) >= 0.5:
            return True
    return False


def _prepare_work(html: str):
    """Parse HTML and strip scripts/navigation/footers/cookie banners/sidebars before choosing main content."""
    work = BeautifulSoup(html or "", "lxml")
    for tag in list(work.find_all(_JUNK_TAGS)):
        try:
            tag.decompose()
        except Exception:
            pass
    for tag in list(work.find_all(True)):
        try:
            if tag.attrs is None:
                continue
            name = (tag.name or "").lower()
            if name in ("nav", "footer", "aside"):
                tag.decompose()
                continue
            if name == "header":
                if tag.find_parent(["article", "main"]) is None:
                    tag.decompose()
                    continue
            if name.startswith((
                "ytd-guide", "ytd-masthead", "ytd-mini-guide", "ytd-popup", "ytd-searchbox",
                "ytd-topbar", "tp-yt-app-drawer", "ytd-sentiment-bar",
            )):
                tag.decompose()
                continue
            role = str(tag.get("role") or "").lower()
            if role in _JUNK_ROLES:
                tag.decompose()
                continue
            if tag.has_attr("hidden") or str(tag.get("aria-hidden") or "").lower() == "true":
                tag.decompose()
                continue
            style = (tag.get("style") or "").replace(" ", "").lower()
            if "display:none" in style or "visibility:hidden" in style:
                tag.decompose()
                continue
            data_cy = str(tag.get("data-cy") or "").lower()
            if data_cy.startswith(("txttooltip", "video-tooltip", "play-button", "pause-button")):
                tag.decompose()
                continue
            ident = ((tag.get("id") or "") + " " + " ".join(tag.get("class") or [])).strip()
            if ident and _JUNK_IDENT_RE.search(" " + ident + " "):
                tag.decompose()
                continue
            if name == "form" and tag.find_parent(["article", "main"]) is None:
                tag.decompose()
                continue
        except Exception:
            continue
    return work


def _content_stats(node) -> dict:
    raw = node.get_text("\n", strip=True) if node is not None else ""
    lines = [" ".join(ln.split()) for ln in raw.splitlines() if ln.strip()]
    text = "\n".join(lines)
    plain_len = len(re.sub(r"\s+", "", text))
    link_text = " ".join(a.get_text(" ", strip=True) for a in node.find_all("a")) if node is not None else ""
    link_len = len(re.sub(r"\s+", "", link_text))
    link_density = min(1.0, link_len / max(1, plain_len))
    boiler_n = 0
    short_n = 0
    for ln in lines:
        norm = _normalize_for_boiler(ln)
        if len(re.sub(r"\s+", "", ln)) <= 10:
            short_n += 1
        if norm in _BOILERPLATE_LINES:
            boiler_n += 1
        elif len(norm) <= 40:
            ws = norm.split()
            if ws and all((w in _BOILERPLATE_WORDS or w in {x.replace(" ", "") for x in _BOILERPLATE_LINES}) for w in ws):
                boiler_n += 1
    n_lines = max(1, len(lines))
    punct_n = len(re.findall(r"[，。；！？、,.;!?]", text))
    return {
        "text": text, "lines": lines, "plain_len": plain_len,
        "link_density": link_density,
        "boiler_ratio": boiler_n / n_lines if lines else 1.0,
        "short_ratio": short_n / n_lines if lines else 1.0,
        "punct_n": punct_n,
    }


def _is_low_quality(stats: dict) -> bool:
    n = int(stats.get("plain_len") or 0)
    if n < 80:
        return True
    ld = float(stats.get("link_density") or 0)
    if ld > 0.62:
        return True
    if float(stats.get("boiler_ratio") or 0) >= 0.45 and n < 1500:
        return True
    if float(stats.get("short_ratio") or 0) >= 0.8 and n < 600:
        return True
    if n < 400 and _looks_like_boilerplate_text(stats.get("text") or ""):
        return True
    return False


def _score_candidate(node, stats: dict, tier: int) -> float:
    n = int(stats.get("plain_len") or 0)
    if n < 30:
        return 0.0
    score = float(n)
    ld = float(stats.get("link_density") or 0)
    if ld > 0.2:
        score *= max(0.05, 1.0 - (ld - 0.2) * 2.2)
    score *= max(0.2, 1.0 - float(stats.get("boiler_ratio") or 0) * 1.6)
    score *= max(0.35, 1.0 - float(stats.get("short_ratio") or 0) * 0.5)
    if n >= 200 and stats.get("punct_n"):
        pr = stats["punct_n"] / n
        if pr > 0.015:
            score *= 1.15
    if tier == 1:
        score *= 1.3
    elif tier == 2:
        score *= 1.12
    name = (getattr(node, "name", "") or "").lower()
    if name == "body":
        score *= 0.55
    elif name in ("html", "[document]"):
        score *= 0.2
    return max(0.0, score)


def _paragraph_fallback(work):
    """When no container wins, assemble meaningful paragraphs/headings across the page."""
    blocks = []
    seen_txt = set()
    for tag in work.find_all(["h1", "h2", "h3", "h4", "p", "li", "blockquote", "pre", "figcaption"]):
        if tag.find(["p", "li", "blockquote", "pre", "h1", "h2", "h3", "h4"]) is not None:
            continue
        txt = " ".join(tag.get_text(" ", strip=True).split())
        if len(txt) < (10 if tag.name in ("h1", "h2", "h3", "h4") else 25):
            continue
        key = txt[:160]
        if key in seen_txt:
            continue
        seen_txt.add(key)
        blocks.append(str(tag))
        if len(blocks) >= 300:
            break
    if not blocks:
        return None
    try:
        synth = BeautifulSoup("<div class=\"hv-collected-body\">" + "".join(blocks) + "</div>", "lxml").find("div")
    except Exception:
        return None
    return synth


def _select_main_content(work):
    candidates = []
    seen = set()

    def add(node, tier):
        if node is None:
            return
        if id(node) in seen:
            return
        seen.add(id(node))
        candidates.append((node, tier))

    for sel in (
        "article", "main", "[role=main]", "[itemprop=articleBody]", "#js_content",
        ".rich_media_area_primary", ".article-content", ".article_body", ".article-body",
        ".post-content", ".entry-content", ".content-body", ".story-body", ".detail-content",
        ".news-content", ".markdown-body", ".prose", "ytd-watch-metadata", "#description",
        "ytd-text-inline-expander",
    ):
        try:
            for node in work.select(sel):
                add(node, 1)
        except Exception:
            continue
    for tag in work.find_all(["div", "section", "td"]):
        ident = (tag.get("id") or "") + " " + " ".join(tag.get("class") or [])
        if re.search(
            r"article|content|post|entry|detail|main|text|body|rich_media|zw|story|markdown|prose|blog|news|description",
            ident, re.I,
        ):
            add(tag, 2)
    add(work.body or work, 3)

    best_node, best_stats, best_score, best_text = None, {}, 0.0, ""
    for node, tier in candidates:
        try:
            st = _content_stats(node)
        except Exception:
            continue
        sc = _score_candidate(node, st, tier)
        if sc > best_score:
            best_node, best_stats, best_score = node, st, sc
            best_text = st["text"]

    # 如果最佳容器仍然是低价值内容（菜单/页脚/登录壳），尝试跨容器收集真正的段落
    if _is_low_quality(best_stats) if best_stats else True:
        fb = _paragraph_fallback(work)
        if fb is not None:
            fst = _content_stats(fb)
            fsc = _score_candidate(fb, fst, 2)
            if fsc > best_score and not _is_low_quality(fst):
                best_node, best_stats, best_score, best_text = fb, fst, fsc, fst["text"]

    # 清理文本行
    lines = []
    for ln in (best_text or "").splitlines():
        ln = " ".join(ln.split())
        if not ln:
            continue
        if len(ln) <= 2 and lines:
            continue
        lines.append(ln)
    best_text = "\n".join(lines).strip()
    return best_node, best_text, best_stats, best_score


def _extract_video_metadata(html: str, soup) -> dict:
    meta = {"description": "", "channel": "", "upload_date": "", "duration": "", "title": ""}

    def consider(node):
        if not isinstance(node, dict):
            return
        typ = node.get("@type")
        types = typ if isinstance(typ, list) else [typ]
        if not any(str(t).lower() == "videoobject" for t in types if t):
            return
        meta["title"] = str(node.get("name") or meta["title"] or "").strip()
        if node.get("description"):
            meta["description"] = str(node.get("description")).strip()
        if node.get("uploadDate"):
            meta["upload_date"] = str(node.get("uploadDate")).strip()[:10]
        if node.get("duration"):
            meta["duration"] = str(node.get("duration")).strip()
        author = node.get("author")
        if isinstance(author, dict) and author.get("name"):
            meta["channel"] = str(author["name"]).strip()
        elif isinstance(author, list) and author and isinstance(author[0], dict):
            meta["channel"] = str(author[0].get("name") or "").strip()

    for sc in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = sc.string or sc.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
            elif isinstance(cur, dict):
                consider(cur)
                if isinstance(cur.get("@graph"), list):
                    stack.extend(cur["@graph"])

    raw_html = html or ""
    if not meta["description"]:
        m = re.search(r'"shortDescription":"((?:\\.|[^"\\])*)"', raw_html)
        if m:
            try:
                meta["description"] = json.loads('"' + m.group(1) + '"').strip()
            except Exception:
                pass
    if not meta["channel"]:
        m = re.search(r'"(?:ownerChannelName|author)":"((?:\\.|[^"\\])*)"', raw_html)
        if m:
            try:
                meta["channel"] = json.loads('"' + m.group(1) + '"').strip()
            except Exception:
                pass
    if meta["duration"]:
        d = meta["duration"]
        m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$", d)
        if m:
            h, mi, se = int(m.group(1) or 0), int(m.group(2) or 0), int(float(m.group(3) or 0))
            parts = []
            if h:
                parts.append(f"{h} 小时")
            if mi:
                parts.append(f"{mi} 分")
            if se or not parts:
                parts.append(f"{se} 秒")
            meta["duration"] = " ".join(parts)
    return meta


def _synthetic_main_html(title: str, md_text: str, url: str, empty_note: str = "") -> str:
    parts: list[str] = []
    for line in (md_text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("## "):
            parts.append(f"<h2>{html_lib.escape(s[3:])}</h2>")
        elif s.startswith("# "):
            parts.append(f"<h1>{html_lib.escape(s[2:])}</h1>")
        elif s.startswith("> "):
            parts.append(f"<blockquote><p>{html_lib.escape(s[2:])}</p></blockquote>")
        elif s.startswith("- "):
            parts.append(f"<p>• {html_lib.escape(s[2:])}</p>")
        else:
            parts.append(f"<p>{html_lib.escape(s)}</p>")
    if empty_note:
        parts.append(f"<p>{html_lib.escape(empty_note)}</p>")
    body = "\n".join(parts) or f"<p>{html_lib.escape(empty_note or title or '')}</p>"
    return (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<base href=\"{html_lib.escape(url, quote=True)}\">\n"
        f"<title>{html_lib.escape(title or '正文')}</title>\n"
        "<style>body{margin:0;background:#fff;color:#1a1a1a;}article.hv-rich-body{max-width:900px;margin:24px auto;padding:0 18px;line-height:1.75;box-sizing:border-box;}article.hv-rich-body h1,article.hv-rich-body h2{margin:1em 0 .5em;line-height:1.4;}article.hv-rich-body p{margin:.6em 0;}</style>\n"
        "</head>\n<body>\n<article class=\"hv-rich-body\">\n" + body + "\n</article>\n</body>\n</html>"
    )


def _abs_url(base: str, raw: str) -> str:
    raw = (raw or "").strip()
    if not raw or _is_bad_url(raw):
        return raw
    try:
        return urljoin(base, raw)
    except Exception:
        return raw


def _fix_rich_soup(node, url: str) -> None:
    """Resolve relative URLs, drop hidden/junk nodes, and lift inline CSS emphasis to semantic tags."""
    for tag in list(node.find_all(True)):
        if tag.attrs is None:
            continue
        style = (tag.get("style") or "").lower()
        if tag.get("hidden") is not None or tag.get("aria-hidden") == "true" or "display:none" in style.replace(" ", "") or "display: none" in style:
            tag.decompose()
            continue
    for tag in list(node.find_all(["a", "area"], href=True)):
        tag["href"] = _abs_url(url, tag.get("href", ""))
    for img in list(node.find_all("img")):
        src = ""
        for attr in ("src", "data-src", "data-original", "data-lazy-src", "data-url"):
            v = img.get(attr)
            if v and not _is_bad_url(v) and not v.startswith("data:"):
                src = v
                break
        if not src and img.get("srcset"):
            src = img["srcset"].split(",")[0].strip().split(" ")[0]
        if src:
            img["src"] = _abs_url(url, src)
        for attr in ("srcset", "data-src", "data-original", "data-lazy-src", "data-url", "loading"):
            if img.get(attr) is not None:
                try:
                    del img[attr]
                except Exception:
                    pass
    # 把常见内联样式（加粗/斜体/下划线）提升为 Markdown 能识别的语义标签
    for tag in list(node.find_all(["span", "font"])):
        style = (tag.get("style") or "").lower()
        bold = bool(re.search(r"font-weight\s*:\s*(bold|[6-9]00)", style))
        italic = "font-style:italic" in style.replace(" ", "") or "font-style: oblique" in style
        underline = "text-decoration" in style and "underline" in style
        if bold and tag.name == "span":
            tag.name = "strong"
        elif italic and tag.name == "span":
            tag.name = "em"
        elif underline and tag.name == "span":
            tag.name = "u"


def _clean_md(md: str) -> str:
    md = (md or "").replace("\xa0", " ").replace("\u200b", "")
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n[ \t]+\n", "\n\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    # markdownify 有时会在中文标点/汉字间插入多余空格，压缩但不破坏英文单词
    md = re.sub(r"[ \t]{2,}", " ", md)
    return md.strip()


def _md_to_plain(md: str) -> str:
    """从保留格式的 Markdown 生成干净可读的纯文本（用于摘要/分类/正文.txt）。"""
    out: list[str] = []
    in_fence = False
    for ln in (md or "").splitlines():
        s = ln.strip()
        if s.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if not in_fence and re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$", s):
            continue
        t = ln
        if not in_fence:
            t = re.sub(r"^#{1,6}\s*", "", t)
            t = re.sub(r"^\s*(?:>\s?)+", "", t)
            t = re.sub(r"^\s*([-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?", "", t)
            t = re.sub(r"!\[([^\]]*)\]\([^)]+\)", lambda m: ("[图片] " + m.group(1)).strip(), t)
            t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: m.group(1), t)
            t = re.sub(r"`([^`]*)`", r"\1", t)
            t = re.sub(r"<[^>]+>", "", t)
            t = re.sub(r"\*\*(.*?)\*\*|__(.*?)__", lambda m: m.group(1) or m.group(2) or "", t)
            t = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", t)
            t = re.sub(r"~~(.*?)~~", r"\1", t)
            if "|" in t:
                t = " | ".join(p.strip() for p in t.strip("|").split("|"))
        t = html_lib.unescape(t).strip()
        if t:
            out.append(t)
    # 合并段落间多余空行
    text = "\n".join(out)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def _build_rich_text(original_html: str, best_node, original_soup, url: str, title: str, main_text: str) -> tuple[str, str]:
    raw_node_html = str(best_node)
    # ---------- Markdown ----------
    md_soup = BeautifulSoup(raw_node_html, "lxml")
    _fix_rich_soup(md_soup, url)
    if _RichMarkdownConverter is not None:
        md = _RichMarkdownConverter(
            heading_style="ATX",
            bullets="-",
            escape_asterisks=False,
            escape_underscores=False,
            strip=["script", "style", "noscript", "svg", "template", "iframe"],
        ).convert(str(md_soup))
        main_md = _clean_md(md)
    else:
        main_md = main_text
    if not main_md:
        main_md = main_text

    # ---------- 独立可阅读的富文本正文 HTML（保留原页面样式） ----------
    html_soup = BeautifulSoup(raw_node_html, "lxml")
    _fix_rich_soup(html_soup, url)
    # 收集原页面样式，保证正文片段仍按原样式显示
    head_parts = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<base href="{html_lib.escape(url, quote=True)}">',
        f'<title>{html_lib.escape(title or "正文")}</title>',
    ]
    for st in original_soup.find_all("style"):
        css = st.string or st.get_text() or ""
        if css.strip():
            head_parts.append(f"<style>{css}</style>")
    for lk in original_soup.find_all("link", href=True):
        rel = " ".join(lk.get("rel") or []).lower()
        if "stylesheet" in rel:
            href_abs = _abs_url(url, lk.get("href", ""))
            if href_abs.startswith(("http://", "https://")):
                media = lk.get("media")
                med = f' media="{html_lib.escape(media, quote=True)}"' if media else ""
                head_parts.append(f'<link rel="stylesheet" href="{html_lib.escape(href_abs, quote=True)}"{med}>')
    head_parts.append(
        "<style>body{margin:0;background:#fff;color:#1a1a1a;}"
        "article.hv-rich-body{max-width:900px;margin:24px auto;padding:0 18px;line-height:1.75;box-sizing:border-box;}"
        "article.hv-rich-body img{max-width:100%;height:auto;}"
        "article.hv-rich-body table{max-width:100%;border-collapse:collapse;}"
        "article.hv-rich-body pre{overflow:auto;}</style>"
    )
    main_html = (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n" + "\n".join(head_parts) +
        "\n</head>\n<body>\n<article class=\"hv-rich-body\">\n" + str(html_soup) +
        "\n</article>\n</body>\n</html>"
    )
    return main_md, main_html