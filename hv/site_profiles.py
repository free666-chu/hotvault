# -*- coding: utf-8 -*-
"""站点专属解析策略。

每个已添加的站点按域名匹配一个 profile，各自用最可靠的发现/解析路径：
- 新闻/科技站：官方 RSS 或首页文章链接发现，再交给正文抽取器
- 36氪：首页必须浏览器渲染
- YouTube：yt-dlp 搜索真实视频，视频页抽取标题/频道/简介
- TikTok：公开数据接口拿到文案、作者、互动数据、封面与视频地址
- X：登录墙，改用美国趋势榜（话题/排名/讨论量/搜索链接）
- Instagram：登录墙/限流，改用 Bing News RSS 抓最新资讯文章
- Sky News：原站 403，改用官方 RSS 摘要 + 配图
- Al Jazeera：官方新闻站 RSS + 正文
所有策略都不调用大模型；失败时返回空列表由调用方决定是否走通用逻辑。
"""
from __future__ import annotations

import html as html_lib
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup

from . import paths, scraper, store

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

# ---------------------------------------------------------------------------
# profile 元信息（用于 API / 前端展示）
# ---------------------------------------------------------------------------

PROFILES = {
    "ithome": {
        "label": "IT之家 · RSS + 正文",
        "strategy": "官方 RSS 发现最新文章，逐篇抓取正文、图片；RSS 条目自带摘要兜底",
        "force_mode": "",
    },
    "sspai": {
        "label": "少数派 · RSS + 正文",
        "strategy": "官方 RSS 发现文章，抓取正文、图片与附件；首页文章链接补足数量",
        "force_mode": "",
    },
    "36kr": {
        "label": "36氪 · 热榜接口 + 正文阅读",
        "strategy": "官方热榜接口发现 50 条热门文章，再经 HTTP 正文阅读通道提取完整正文、作者、发布时间与图片（不调用大模型）；失败时保存热榜摘要",
        "force_mode": "",
    },
    "thepaper": {
        "label": "澎湃新闻 · 文章链接 + 正文",
        "strategy": "抓取首页并筛选 newsDetail_forward 文章链接，逐篇提取正文与图片",
        "force_mode": "",
    },
    "x": {
        "label": "推特/X · 趋势话题 + 相关新闻正文",
        "strategy": "X 首页需要登录；从美国趋势榜（Trends24）获取话题、排名、讨论量，再为每个趋势话题匹配 Bing News RSS 的真实新闻报道，逐篇抓取新闻正文、图片与译文（不再输出只有排名和链接的空白榜单卡）",
        "force_mode": "",
    },
    "youtube": {
        "label": "YouTube · yt-dlp + 视频元数据",
        "strategy": "yt-dlp 搜索真实视频，再抓视频页标题、频道、发布时间、简介",
        "force_mode": "",
    },
    "instagram": {
        "label": "Instagram · 最新资讯 RSS 兜底",
        "strategy": "Instagram 强制登录并限流；改抓 Bing News RSS 的 Instagram 最新资讯与文章正文",
        "force_mode": "",
    },
    "bbc": {
        "label": "BBC · RSS + 正文",
        "strategy": "BBC 官方新闻 RSS 发现文章，抓取正文、图片；RSS 摘要兜底",
        "force_mode": "",
    },
    "guardian": {
        "label": "The Guardian · 首页文章 + 正文",
        "strategy": "抓取 Guardian 首页并筛选日期路径文章链接，逐篇抽取长正文与图片",
        "force_mode": "",
    },
    "npr": {
        "label": "NPR · RSS + 正文",
        "strategy": "NPR 官方新闻 RSS 发现文章，抓取正文与图片；首页文章链接补足数量",
        "force_mode": "",
    },
    "skynews": {
        "label": "Sky News · 官方 RSS 摘要",
        "strategy": "原站对自动抓取返回 403；改用官方 RSS 保存标题、摘要、发布时间与配图",
        "force_mode": "",
    },
    "aljazeera": {
        "label": "Al Jazeera · RSS + 正文",
        "strategy": "半岛电视台官方新闻 RSS 发现文章，逐篇抓取正文与图片",
        "force_mode": "",
    },
    "tiktok": {
        "label": "TikTok · 公开接口 + 视频文件",
        "strategy": "公开数据接口获取热门视频文案、作者、播放/点赞数据、封面与视频下载地址",
        "force_mode": "",
    },
}

_HOST_RULES = [
    ("ithome", lambda h: h == "ithome.com" or h.endswith(".ithome.com")),
    ("sspai", lambda h: h == "sspai.com" or h.endswith(".sspai.com")),
    ("36kr", lambda h: h == "36kr.com" or h.endswith(".36kr.com")),
    ("thepaper", lambda h: h == "thepaper.cn" or h.endswith(".thepaper.cn")),
    ("x", lambda h: h in ("x.com", "twitter.com") or h.endswith(".twitter.com")),
    ("youtube", lambda h: h in ("youtube.com", "youtu.be") or h.endswith(".youtube.com")),
    ("instagram", lambda h: h == "instagram.com" or h.endswith(".instagram.com")),
    ("bbc", lambda h: h == "bbc.co.uk" or h.endswith(".bbc.co.uk") or h == "bbc.com" or h.endswith(".bbc.com")),
    ("guardian", lambda h: h == "theguardian.com" or h.endswith(".theguardian.com")),
    ("npr", lambda h: h == "npr.org" or h.endswith(".npr.org")),
    ("skynews", lambda h: "skynews" in h or h.endswith("sky.com")),
    ("aljazeera", lambda h: h == "aljazeera.com" or h.endswith(".aljazeera.com") or h == "aljazeera.net" or h.endswith(".aljazeera.net")),
    ("tiktok", lambda h: h == "tiktok.com" or h.endswith(".tiktok.com")),
]


def fetch_steam_trailers(appid: str, limit: int = 2, timeout: int = 20) -> list[dict]:
    """通过 Steam 官方 appdetails 接口拿商店页游戏预告片（带声音的 HLS/DASH）。

    商店页 HTML 里的 <video> 大多是无声循环预览素材，不应直接当成视频素材下载。
    """
    appid = re.sub(r"\D", "", str(appid or ""))
    if not appid:
        return []
    try:
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        url = f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=US&l=en"
        resp = requests.get(
            url,
            headers={"User-Agent": UA, "Accept": "application/json", "Accept-Language": "en-US,en;q=0.9"},
            timeout=timeout,
            verify=False,
        )
        resp.raise_for_status()
        payload = resp.json() or {}
        block = payload.get(str(appid)) or payload.get(appid) or {}
        data = block.get("data") if isinstance(block, dict) else None
        if not isinstance(data, dict):
            return []
        out: list[dict] = []
        for m in (data.get("movies") or [])[: max(1, int(limit or 1))]:
            if not isinstance(m, dict):
                continue
            mp4 = m.get("mp4") if isinstance(m.get("mp4"), dict) else {}
            u = m.get("hls_h264") or m.get("dash_h264") or mp4.get("max") or mp4.get("480")
            if not u or not str(u).startswith(("http://", "https://")):
                continue
            out.append({
                "url": str(u),
                "kind": "视频",
                "text": f"Steam 官方预告片：{m.get('name') or 'Trailer'}",
                "source": "steam-trailer",
            })
        return out
    except Exception:
        return []


def profile_id_for_url(url: str) -> str:
    try:
        host = (urlsplit(url or "").hostname or "").lower()
    except Exception:
        return ""
    for pid, test in _HOST_RULES:
        try:
            if test(host):
                return pid
        except Exception:
            continue
    return ""


def profile_for_url(url: str) -> dict | None:
    pid = profile_id_for_url(url)
    if not pid:
        return None
    p = PROFILES[pid]
    return {"id": pid, "label": p["label"], "strategy": p["strategy"], "force_mode": p.get("force_mode", "")}


def describe_site(site: dict) -> dict | None:
    prof = profile_for_url(site.get("url", ""))
    if not prof:
        return None
    return {
        "id": prof["id"], "label": prof["label"], "strategy": prof["strategy"],
        "force_mode": prof.get("force_mode", ""),
    }


def effective_mode(site: dict, profile: dict | None = None) -> str:
    prof = profile or profile_for_url(site.get("url", ""))
    if prof and prof.get("force_mode"):
        return prof["force_mode"]
    return (site.get("mode") or "auto").lower()


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

_TRACKING_KEYS = {
    "ocid", "cmpid", "xtor", "ns_mchannel", "ns_source", "ns_campaign", "ns_linkname", "ns_fee",
    "ref", "ref_src", "partner", "guccounter", "taid", "fbclid", "gclid", "igshid", "spm",
}


def _clean_url(u: str, base: str = "") -> str:
    if not u:
        return ""
    try:
        u = html_lib.unescape(str(u)).strip()
        if base:
            u = urljoin(base, u)
        if not u.startswith(("http://", "https://")):
            return ""
        p = urlsplit(u)
        qs = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False)
              if not k.lower().startswith(("utm_", "at_")) and k.lower() not in _TRACKING_KEYS]
        return urlunsplit((p.scheme, p.netloc, p.path or "/", urlencode(qs), ""))
    except Exception:
        return ""


def _clean_text(s: str) -> str:
    if not s:
        return ""
    try:
        s = html_lib.unescape(str(s))
        return re.sub(r"\s+", " ", s).strip()
    except Exception:
        return str(s).strip()


def _plain_html(raw: str, limit: int | None = None) -> str:
    if not raw:
        return ""
    try:
        txt = BeautifulSoup(str(raw), "lxml").get_text(" ", strip=True)
    except Exception:
        txt = re.sub(r"<[^>]+>", " ", str(raw))
    txt = _clean_text(txt)
    return txt[:limit] if limit else txt


def _first_img(raw: str) -> str:
    if not raw:
        return ""
    try:
        tag = BeautifulSoup(str(raw), "lxml").find("img")
        if tag and tag.get("src"):
            return str(tag.get("src")).strip()
    except Exception:
        pass
    return ""


def _abs_tikwm(u: str) -> str:
    u = (u or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("/"):
        return "https://www.tikwm.com" + u
    return u


def _md_plain(md: str) -> str:
    out = []
    for ln in (md or "").splitlines():
        if ln.strip().startswith(("```", "~~~")):
            continue
        ln = re.sub(r"^#{1,6}\s*", "", ln)
        ln = re.sub(r"!\[([^\]]*)\]\([^)]+\)", lambda m: ("[图片] " + m.group(1)).strip(), ln)
        ln = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", lambda m: f"{m.group(1)} ({m.group(2)})", ln)
        ln = re.sub(r"`([^`]*)`", r"\1", ln)
        ln = re.sub(r"<[^>]+>", "", ln)
        ln = re.sub(r"\*\*(.*?)\*\*|__(.*?)__", lambda m: m.group(1) or m.group(2) or "", ln)
        ln = re.sub(r"^\s*>\s?", "", ln)
        out.append(ln)
    return "\n".join(out).strip()


def _md_to_html(title: str, md: str, source_url: str = "") -> str:
    """把专用解析的 Markdown 转成简单可读 HTML（用于原版/正文.html 与翻译）。"""
    def inline(raw: str) -> str:
        txt = html_lib.escape(raw)
        txt = re.sub(r"!\[([^\]]*)\]\((https?://[^)]+)\)",
                     lambda m: f'<img src="{m.group(2)}" alt="{m.group(1)}" loading="lazy">', txt)
        txt = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', txt)
        txt = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", txt)
        return txt

    blocks = []
    in_list = False
    for raw in (md or "").splitlines():
        ln = raw.rstrip()
        s = ln.strip()
        if not s:
            if in_list:
                blocks.append("</ul>")
                in_list = False
            continue
        if s.startswith(("- ", "* ")):
            if not in_list:
                blocks.append("<ul>")
                in_list = True
            blocks.append(f"<li>{inline(s[2:].strip())}</li>")
            continue
        if in_list:
            blocks.append("</ul>")
            in_list = False
        if s.startswith("#"):
            level = min(3, max(2, len(s) - len(s.lstrip("#"))))
            txt = html_lib.escape(s.lstrip("#").strip())
            blocks.append(f"<h{level}>{txt}</h{level}>")
        elif s.startswith(">"):
            blocks.append(f"<blockquote>{inline(s.lstrip('>').strip())}</blockquote>")
        else:
            blocks.append(f"<p>{inline(s)}</p>")
    if in_list:
        blocks.append("</ul>")
    body = "\n".join(blocks)
    if source_url:
        body += f'\n<p class="source"><a href="{html_lib.escape(source_url, quote=True)}">查看原文</a></p>'
    return f"<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\"><title>{html_lib.escape(title or '')}</title></head><body><article>{body}</article></body></html>"


def _page_doc(title: str, md: str, source_url: str = "") -> str:
    return _md_to_html(title, md, source_url)


# ---------------------------------------------------------------------------
# RSS / Atom
# ---------------------------------------------------------------------------

def _feed_text(node) -> str:
    if node is None:
        return ""
    return _clean_text(node.get_text(" ", strip=True))


def _parse_feed(xml_text: str, base_url: str = "", limit: int = 120) -> list[dict]:
    if not xml_text or not str(xml_text).strip():
        return []
    try:
        soup = BeautifulSoup(str(xml_text), "xml")
    except Exception:
        soup = BeautifulSoup(str(xml_text), "html.parser")
    out: list[dict] = []
    for node in soup.find_all(["item", "entry"])[:limit]:
        title = _feed_text(node.find("title"))
        link = ""
        for ltag in node.find_all("link"):
            href = (ltag.get("href") or "").strip()
            text = _clean_text(ltag.get_text(" ", strip=True))
            rel = (ltag.get("rel") or "").lower()
            if href and (rel in ("", "alternate")):
                link = urljoin(base_url, href) if base_url else href
                break
            if text and text.startswith(("http://", "https://")):
                link = text
                break
        if not link:
            g = node.find("guid")
            gtxt = _feed_text(g)
            if gtxt.startswith(("http://", "https://")):
                link = gtxt
        link = _clean_url(link, base_url)
        if not link:
            continue

        desc_node = node.find("description") or node.find("summary")
        content_node = node.find("encoded") or node.find("content:encoded")
        if content_node is None:
            for c in node.find_all(True):
                if getattr(c, "name", "") in ("content",):
                    content_node = c
                    break
        desc_html = str(desc_node) if desc_node is not None else ""
        content_html = str(content_node) if content_node is not None else ""
        summary = _plain_html(desc_html)
        content_text = _plain_html(content_html)
        if not summary and content_text:
            summary = content_text[:400]

        pub = ""
        for tag_name in ("pubDate", "published", "updated", "dc:date", "date"):
            t = node.find(tag_name)
            if t is not None and t.get_text(strip=True):
                pub = _clean_text(t.get_text(" ", strip=True))
                break
        if not pub:
            for t in node.find_all(True):
                nm = (getattr(t, "name", "") or "").lower()
                if nm.endswith("date") and t.get_text(strip=True):
                    pub = _clean_text(t.get_text(" ", strip=True))
                    break

        image = ""
        for enc in node.find_all("enclosure"):
            ct = (enc.get("type") or "").lower()
            u = enc.get("url") or ""
            if u and (ct.startswith("image/") or re.search(r"\.(jpg|jpeg|png|webp|gif)(\?|$)", u, re.I)):
                image = urljoin(base_url, u) if base_url else u
                break
        if not image:
            for mc in node.find_all(["media:content", "media:thumbnail"]):
                u = mc.get("url") or ""
                if u:
                    image = urljoin(base_url, u) if base_url else u
                    break
        if not image:
            image = _first_img(content_html) or _first_img(desc_html)
            if image and base_url:
                image = urljoin(base_url, image)

        author = ""
        for an in ("dc:creator", "author", "creator"):
            at = node.find(an)
            if at is not None:
                nm = at.find("name")
                author = _clean_text((nm or at).get_text(" ", strip=True))
                if author:
                    break

        out.append({
            "title": title, "url": link, "summary": summary[:1200], "content": content_text[:8000],
            "published_at": pub, "image": image, "author": author,
        })
    return out


def _feed_items(feed_url: str, timeout: float = 20, limit: int = 120) -> list[dict]:
    xml_text = ""
    try:
        r = scraper.quick_fetch_text(feed_url, timeout=timeout)
        xml_text = r.get("text") or ""
    except Exception:
        xml_text = ""
    low = (xml_text or "").lower()
    if not xml_text.strip() or ("<rss" not in low and "<feed" not in low and "<rdf" not in low):
        try:
            p = scraper.fetch_page(feed_url, mode="http", timeout=timeout)
            if p.get("ok") and p.get("html"):
                xml_text = p["html"]
        except Exception:
            pass
    return _parse_feed(xml_text, feed_url, limit=limit)


def fetch_msn_article(url: str, timeout: int = 20):
    """MSN 文章页是 JS 空壳（HTML 只有脚本），改用 MSN 官方内容接口取正文。

    接口：https://assets.msn.com/content/view/v2/Detail/{locale}/{articleId}
    返回 JSON 的 title / abstract / body(HTML 片段) / imageResources / publishedDateTime。
    纯 HTTP，不调用大模型。成功返回 (parsed, 重建后的 HTML 文档)，失败返回 None。
    """
    from . import extractor  # 局部导入，避免循环依赖
    m = re.search(r"msn\.com/([a-z]{2}-[a-z]{2})/.*?/ar-([A-Za-z0-9]+)", url or "", re.I)
    if not m:
        return None
    locale, aid = m.group(1).lower(), m.group(2)
    api = f"https://assets.msn.com/content/view/v2/Detail/{locale}/{aid}"
    d = None
    for attempt in range(2):
        try:
            r = requests.get(api, headers={"User-Agent": UA, "Accept": "application/json",
                                           "Referer": "https://www.msn.com/"}, timeout=max(8, int(timeout or 20)))
            if r.status_code == 200:
                d = r.json()
                break
        except Exception:
            pass
        if attempt == 0:
            time.sleep(0.6)
    if not isinstance(d, dict):
        return None
    body_raw = d.get("body") if isinstance(d, dict) else ""
    if not isinstance(body_raw, str) or len(body_raw) < 40:
        return None
    try:
        body_soup = BeautifulSoup(body_raw, "lxml")
    except Exception:
        return None
    plain_body = _clean_text(body_soup.get_text(" ", strip=True))
    if len(plain_body) < 80:
        return None
    img_map: dict[str, str] = {}
    for im in d.get("imageResources") or []:
        if not isinstance(im, dict):
            continue
        key = str(im.get("cmsId") or "").split("/")[-1]
        if key and im.get("url"):
            img_map[key] = str(im["url"])
    for node in body_soup.find_all("img"):
        did = str(node.get("data-document-id") or "").split("/")[-1]
        src = node.get("src") or img_map.get(did) or ""
        if src:
            node["src"] = src
        else:
            node.decompose()
    title = _clean_text(str(d.get("title") or ""))
    doc = ("<!doctype html><html><head><meta charset=\"utf-8\">"
           f"<title>{html_lib.escape(title)}</title></head><body><article>{body_soup}</article></body></html>")
    try:
        parsed = extractor.parse_page(doc, url)
    except Exception:
        return None
    if (parsed.get("quality") or {}).get("level") in ("low", "summary"):
        return None
    if title:
        parsed["title"] = title
    abstract = _clean_text(str(d.get("abstract") or ""))
    if abstract:
        parsed["description"] = abstract[:500]
    pub = str(d.get("publishedDateTime") or "")
    if pub:
        try:
            parsed["published_at"] = datetime.fromisoformat(pub.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
        except Exception:
            parsed["published_at"] = pub[:16].replace("T", " ")
    imgs = list(parsed.get("images") or [])
    for im in d.get("imageResources") or []:
        u = str(im.get("url") or "") if isinstance(im, dict) else ""
        if u and u not in imgs:
            imgs.append(u)
    parsed["images"] = imgs[:12]
    try:
        provider = (d.get("provider") or {}).get("name") if isinstance(d.get("provider"), dict) else ""
        authors = "、".join([a.get("name", "") for a in (d.get("authors") or []) if isinstance(a, dict) and a.get("name")])
        credit = " · ".join([x for x in (f"来源：{provider}" if provider else "", f"作者：{authors}" if authors else "") if x])
        if credit and parsed.get("main_md") and credit not in parsed["main_md"]:
            parsed["main_md"] = f"> {credit}\n\n{parsed['main_md']}"
    except Exception:
        pass
    return parsed, doc


def build_feed_parsed(item: dict, label: str = "官方 RSS 摘要") -> dict:
    """把一个 feed 条目转成 extractor.parse_page 兼容的 parsed 结构。"""
    title = _clean_text(item.get("title") or "")
    url = _clean_url(item.get("url") or "")
    summary = _clean_text(item.get("summary") or "")
    content = _clean_text(item.get("content") or "")
    image = _clean_url(item.get("image") or "")
    parts = []
    if summary:
        parts.append(f"### 摘要\n\n{summary}")
    if content and len(content) > len(summary) + 40 and content not in summary:
        parts.append(f"### 原文摘录\n\n{content[:6000]}")
    if not parts:
        parts.append(f"> {label}：{title}")
    md = "\n\n".join(parts)
    main_text = _md_plain(md)
    q_reason = {
        "rss": "官方 RSS：页面不可直抓或正文未通过质量筛选，已保存标题、摘要、发布时间与配图",
        "summary": "原站仅返回官方摘要：已保存标题、摘要、发布时间与配图，可点击原文链接查看全文",
    }.get(item.get("_fallback_kind", "summary"), "已保存标题、摘要、发布时间与配图")
    main_html = _md_to_html(title, md, url)
    return {
        "title": title,
        "description": summary[:500],
        "published_at": item.get("published_at", ""),
        "main_text": main_text,
        "main_md": md,
        "main_html": main_html,
        "clean_html": main_html,
        "links": ([{"url": url, "text": title or "原文链接"}] if url else []),
        "attachments": [],
        "images": ([image] if image else []),
        "quality": {"level": "feed", "score": 55, "reason": f"{label} — {q_reason}"},
        "_feed_source": item.get("_feed_source", ""),
    }


def _norm_pub_time(raw: str) -> str:
    """把 RSS 的 RFC 发布时间转成 YYYY-MM-DD HH:MM；无法解析时原样截断。"""
    raw = _clean_text(str(raw or ""))
    if not raw:
        return ""
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            try:
                dt = dt.astimezone()
            except Exception:
                pass
            return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    return raw[:32]


def _bing_news_articles(query: str, limit: int = 5, timeout: float = 15) -> list[dict]:
    """按关键词从 Bing News RSS 取真实新闻条目（标题/链接/摘要/时间/配图），按时间新到旧。"""
    query = (query or "").strip()
    if not query:
        return []
    rss = "https://www.bing.com/news/search?" + urlencode({
        "q": query, "format": "RSS", "setlang": "en-US", "cc": "US",
    })
    try:
        fis = _feed_items(rss, timeout=max(8, int(timeout or 15)), limit=max(limit * 4, 25))
    except Exception:
        fis = []

    def _ts(f: dict) -> float:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(f.get("published_at") or "")
            return dt.timestamp() if dt else 0.0
        except Exception:
            return 0.0

    fis = sorted(fis or [], key=_ts, reverse=True)
    out: list[dict] = []
    seen: set[str] = set()
    for f in fis:
        u = _unwrap_bing_url(f.get("url") or "")
        if not u or u in seen:
            continue
        seen.add(u)
        f = dict(f)
        f["url"] = u
        f["published_at"] = _norm_pub_time(f.get("published_at") or "")
        f["title"] = _clean_text(f.get("title") or "")
        f["summary"] = _clean_text(f.get("summary") or "")
        f["image"] = _clean_url(f.get("image") or "")
        if not f["title"]:
            continue
        out.append(f)
        if len(out) >= limit:
            break
    return out


def build_trend_parsed(item: dict, source_name: str = "热点榜") -> dict:
    """榜单类热点（页面被登录墙/反爬拦截且没有摘要）转成可读的榜单条目卡 + 自动聚合相关报道。"""
    title = _clean_text(item.get("title") or "")
    url = _clean_url(item.get("url") or "")
    hot = _clean_text(str(item.get("hot") or ""))
    hot_txt = hot
    if hot.isdigit() and len(hot) >= 5:
        try:
            n = int(hot)
            hot_txt = (f"{n / 1e8:.1f} 亿" if n >= 1e8 else (f"{n / 1e4:.1f} 万" if n >= 1e4 else str(n)))
        except Exception:
            hot_txt = hot
    # 用于搜索相关报道的关键词：X趋势标题去掉前缀，只留话题关键词
    query = title
    if query.startswith("X趋势"):
        for sep in ("·", "｜", "|"):
            if sep in query:
                query = query.split(sep, 1)[1].strip()
                break
    related: list[dict] = []
    try:
        related = _bing_news_articles(query, 6, 15) if query else []
    except Exception:
        related = []
    lines = ["## 热点榜单条目\n",
             f"- **来源**：{source_name}",
             f"- **标题**：{title}"]
    if hot_txt:
        lines.append(f"- **热度 / 排名**：{hot_txt}")
    if url:
        lines.append(f"- **原链接**：[打开原页面]({url})")
    images: list[str] = []
    links: list[dict] = ([{"url": url, "text": title or "原链接"}] if url else [])
    if related:
        lines.append("\n## 相关报道（自动匹配，可直接阅读摘要与原文）\n")
        for idx, a in enumerate(related, 1):
            at = a.get("title") or ""
            au = a.get("url") or ""
            apub = a.get("published_at") or ""
            asum = a.get("summary") or ""
            lines.append(f"### {idx}. {at}\n")
            meta_bits = []
            if apub:
                meta_bits.append(f"发布时间：{apub}")
            if au:
                meta_bits.append(f"[查看原文]({au})")
                links.append({"url": au, "text": at or f"相关报道{idx}"})
            if meta_bits:
                lines.append(" · ".join(meta_bits) + "\n")
            if asum:
                lines.append(f"{asum[:500]}\n")
            img = a.get("image") or ""
            if img and len(images) < 4 and img not in images:
                images.append(img)
                lines.append(f"![相关报道配图]({img})\n")
        lines.append(f"> 榜单数据来源：{source_name}；相关报道由 Bing News RSS 按话题关键词自动匹配（抓取时间 {datetime.now().strftime('%Y-%m-%d %H:%M')}）。\n")
    else:
        lines.append("\n> 该热点源页面需要登录或被反爬拦截，且暂未匹配到相关新闻报道；可点击原链接查看原始榜单页面。\n")
    md = "\n".join(lines)
    plain = _md_plain(md)
    main_html = _md_to_html(title, md, url)
    desc = f"{source_name} 热点：{title}" + (f"（热度 {hot_txt}）" if hot_txt else "")
    if related:
        desc += "；相关报道：" + "；".join((a.get("title") or "") for a in related[:3])
    return {
        "title": title, "description": desc[:600],
        "published_at": "", "main_text": plain, "main_md": md, "main_html": main_html, "clean_html": main_html,
        "links": links, "attachments": [], "images": images[:4],
        "quality": {"level": "feed" if related else "trend", "score": 68 if related else 50,
                    "reason": (f"{source_name} 榜单条目 + 自动匹配 {len(related)} 条相关报道（标题、摘要、链接、配图）" if related
                               else f"{source_name} 榜单条目：页面被登录墙/反爬拦截，暂未匹配到相关报道")},
    }


def _feed_discovery_item(f: dict, feed_url: str = "", fallback_kind: str = "summary", label: str = "官方 RSS 摘要") -> dict:
    item = {
        "url": f["url"],
        "title": f["title"],
        "title_hint": f["title"],
        "summary": f["summary"][:500],
        "published_at": f.get("published_at", ""),
        "feed_url": feed_url,
    }
    fb = build_feed_parsed({**f, "_fallback_kind": fallback_kind, "_feed_source": feed_url}, label=label)
    item["feed_fallback"] = fb
    return item


# ---------------------------------------------------------------------------
# 页面链接发现
# ---------------------------------------------------------------------------

def _homepage_anchor_items(url: str, mode: str, timeout: float, pattern: str, limit: int = 200,
                           title_from_anchor: bool = False, log=None) -> list[dict]:
    try:
        p = scraper.fetch_page(url, mode=mode, timeout=max(20, int(timeout or 20)))
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"首页抓取异常：{str(e)[:120]}")
        return []
    if not p.get("ok"):
        if log:
            log(f"首页抓取失败：{(p.get('error') or '')[:120]}")
        return []
    final = p.get("url") or url
    try:
        soup = BeautifulSoup(p.get("html") or "", "lxml")
    except Exception:
        return []
    rx = re.compile(pattern, re.I) if pattern else None
    out: list[dict] = []
    seen: set[str] = set()
    for a in soup.select("a[href]"):
        u = _clean_url(a.get("href") or "", final)
        if not u or u in seen:
            continue
        if rx and not rx.search(u):
            continue
        seen.add(u)
        txt = _clean_text(a.get_text(" ", strip=True))
        hint = txt if (title_from_anchor and 8 <= len(txt) <= 120) else ""
        out.append({"url": u, "title": hint, "title_hint": hint, "summary": "", "published_at": ""})
        if len(out) >= limit:
            break
    return out


def _dedupe_items(items: list[dict], limit: int) -> list[dict]:
    out = []
    seen = set()
    for it in items or []:
        u = (it or {}).get("url")
        if not u or u in seen:
            continue
        seen.add(u)
        out.append(it)
        if len(out) >= limit:
            break
    return out


def _discover_feed_and_home(site: dict, limit: int, timeout: float, feed_urls: list[str], home_url: str,
                            home_pattern: str, feed_label: str, log, home_mode: str = "auto",
                            home_title_from_anchor: bool = False, fallback_kind: str = "rss") -> list[dict]:
    out: list[dict] = []
    for fu in feed_urls:
        try:
            fis = _feed_items(fu, timeout=timeout, limit=max(limit, 30))
        except Exception as e:  # noqa: BLE001
            if log:
                log(f"RSS 失败 {fu} → {str(e)[:100]}")
            fis = []
        if fis:
            if log:
                log(f"RSS 发现 {len(fis)} 条：{fu}")
        for f in fis:
            out.append(_feed_discovery_item(f, feed_url=fu, fallback_kind=fallback_kind, label=feed_label))
        out = _dedupe_items(out, max(limit, 200))
        if len(out) >= limit:
            break
    # 如果 RSS 不够，再用首页文章链接补齐（不重复抓已由 RSS 给出的文章）
    if len(out) < limit:
        try:
            anchors = _homepage_anchor_items(home_url, home_mode, timeout, home_pattern, limit=limit * 3,
                                             title_from_anchor=home_title_from_anchor, log=log)
        except Exception:
            anchors = []
        if anchors:
            if log:
                log(f"首页文章链接发现 {len(anchors)} 条：{home_url}")
            out.extend(anchors)
    return _dedupe_items(out, limit)


# ---------------------------------------------------------------------------
# 各站点 discovery
# ---------------------------------------------------------------------------

def _discover_ithome(site, limit, timeout, log, include_subdomains=True):
    return _discover_feed_and_home(
        site, limit, timeout, ["https://www.ithome.com/rss/"], "https://www.ithome.com/",
        r"ithome\.com/\d+/\d+/\d+\.htm", "IT之家 RSS", log, fallback_kind="rss",
    )


def _discover_sspai(site, limit, timeout, log, include_subdomains=True):
    return _discover_feed_and_home(
        site, limit, timeout, ["https://sspai.com/feed"], "https://sspai.com/",
        r"sspai\.com/post/\d+", "少数派 RSS", log, fallback_kind="rss",
    )


def _kr36_hot_list(timeout: float = 20, log=None) -> list[dict]:
    headers = {
        "User-Agent": UA,
        "Content-Type": "application/json",
        "Origin": "https://36kr.com",
        "Referer": "https://36kr.com/",
        "Accept": "application/json, text/plain, */*",
    }
    body = {"partner_id": "web", "timestamp": int(time.time() * 1000),
            "param": {"siteId": 1, "platformId": 2}}
    r = requests.post("https://gateway.36kr.com/api/mis/nav/home/nav/rank/hot", headers=headers, json=body,
                      timeout=max(15, int(timeout or 20)))
    r.raise_for_status()
    data = (r.json().get("data") or {})
    raw = data.get("hotRankList") or data.get("hotList") or []
    out = []
    for idx, x in enumerate(raw):
        m = x.get("templateMaterial") or {}
        iid = str(x.get("itemId") or m.get("itemId") or "").strip()
        title = _clean_text(m.get("widgetTitle") or x.get("title") or "")
        if not iid or not title:
            continue
        pub = ""
        try:
            ts = int(m.get("publishTime") or x.get("publishTime") or 0)
            if ts > 0:
                pub = datetime.fromtimestamp(ts / 1000.0).strftime("%Y-%m-%d %H:%M")
        except Exception:
            pub = ""
        out.append({
            "rank": idx + 1, "id": iid, "title": title, "url": f"https://36kr.com/p/{iid}",
            "author": _clean_text(m.get("authorName") or ""), "published_at": pub,
            "image": m.get("widgetImage") or "", "read": m.get("statRead"), "praise": m.get("statPraise"),
        })
    return out


def _read_via_jina(url: str, timeout: float = 40) -> dict | None:
    """通过公开的 HTTP 阅读通道取回完整正文（纯 HTTP GET，不调用任何大模型）。"""
    try:
        r = requests.get("https://r.jina.ai/" + url, headers={"User-Agent": UA, "Accept": "text/plain"},
                         timeout=max(25, int(timeout or 25) + 12))
        if r.status_code != 200 or len(r.text or "") < 120:
            return None
        txt = r.text
        head, body = (txt.split("Markdown Content:", 1) if "Markdown Content:" in txt else ("", txt))
        title = ""
        m = re.search(r"^Title:\s*(.+)$", head, re.M)
        if m:
            title = _clean_text(m.group(1))
            title = re.sub(r"\s*[-–—]\s*36氪\s*$", "", title).strip()
        published = ""
        m = re.search(r"^Published Time:\s*(.+)$", head, re.M)
        if m:
            published = _clean_text(m.group(1))
        return {"title": title, "published_at": published, "body": body.strip()}
    except Exception:
        return None


def _discover_36kr(site, limit, timeout, log, include_subdomains=True):
    try:
        hot = _kr36_hot_list(timeout=timeout, log=log)
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"36氪热榜接口失败：{type(e).__name__}: {str(e)[:120]}")
        return []
    if not hot:
        if log:
            log("36氪热榜接口返回空列表")
        return []
    if log:
        log(f"36氪热榜接口返回 {len(hot)} 条（标题、作者、发布时间、阅读/点赞、封面）")
    out: list[dict] = []
    full_ok = 0
    for h in hot[:limit]:
        read = _read_via_jina(h["url"], timeout=timeout)
        parsed = None
        if read and len(_md_plain(read.get("body") or "")) >= 200:
            body_md = (read.get("body") or "").strip()[:12000]
            title = read.get("title") or h["title"]
            pub = read.get("published_at") or h["published_at"]
            main_text = _md_plain(body_md)
            images: list[str] = []
            for m in re.finditer(r"!\[[^\]]*\]\((https?://[^)]+)\)", body_md):
                u = _clean_url(m.group(1))
                if u and u not in images:
                    images.append(u)
            cover = _clean_url(h.get("image") or "")
            if cover and cover not in images:
                images.insert(0, cover)
            main_html = _md_to_html(title, body_md, h["url"])
            meta_line = f"> 36氪热榜第 {h['rank']} 名 · 作者：{h['author'] or '未署名'} · 发布时间：{pub or '未知'}"
            parsed = {
                "title": title, "description": main_text[:200], "published_at": pub,
                "main_text": main_text, "main_md": body_md, "main_html": main_html, "clean_html": main_html,
                "links": [{"url": h["url"], "text": title}],
                "attachments": [], "images": images[:30],
                "quality": {"level": "ok", "score": 82,
                            "reason": "36氪专属解析：热榜接口发现 + 正文阅读通道提取完整正文、作者、发布时间与图片"},
            }
            # 在正文开头补一行热榜元信息，便于检索
            parsed["main_md"] = meta_line + "\n\n" + body_md
            parsed["main_html"] = _md_to_html(title, parsed["main_md"], h["url"])
            parsed["clean_html"] = parsed["main_html"]
            full_ok += 1
        else:
            summary = (f"36氪热榜第 {h['rank']} 名 · 作者：{h['author'] or '未署名'} · 发布时间：{h['published_at'] or '未知'}"
                       + (f" · 阅读 {h['read']}" if h.get("read") is not None else "")
                       + (f" · 点赞 {h['praise']}" if h.get("praise") is not None else ""))
            fb = build_feed_parsed({
                "title": h["title"], "url": h["url"], "summary": summary, "content": "",
                "published_at": h["published_at"], "image": h.get("image") or "", "_fallback_kind": "summary",
            }, label="36氪热榜接口")
            parsed = fb
        out.append({
            "url": h["url"], "title": parsed["title"], "title_hint": parsed["title"],
            "summary": parsed.get("description") or parsed["title"], "published_at": parsed.get("published_at", ""),
            "prefetched": {"parsed": parsed, "html": parsed.get("main_html") or "", "mode_used": "36kr-hot+jina-reader"},
        })
    if log:
        log(f"36氪专属解析完成：{len(out)} 条（其中 {full_ok} 篇拿到完整正文，其余保存热榜摘要）")
    return out


def _discover_thepaper(site, limit, timeout, log, include_subdomains=True):
    return _discover_feed_and_home(
        site, limit, timeout, [], "https://www.thepaper.cn/",
        r"thepaper\.cn/newsDetail_forward_\d+", "澎湃新闻", log, home_title_from_anchor=True, fallback_kind="rss",
    )


def _discover_guardian(site, limit, timeout, log, include_subdomains=True):
    items = _homepage_anchor_items(
        "https://www.theguardian.com/", "auto", timeout,
        r"theguardian\.com/[a-z0-9\-]+(?:/[a-z0-9\-]+)*/20\d{2}/[a-z]{3}/\d{2}/[^/?#]+",
        limit=limit, title_from_anchor=False, log=log,
    )
    if len(items) < limit:
        # 首页被拦或数量不够时，用 Guardian 官方栏目的 RSS 补足
        for fu in ("https://www.theguardian.com/world/rss", "https://www.theguardian.com/us-news/rss",
                   "https://www.theguardian.com/international/rss"):
            if len(items) >= limit:
                break
            fis = _feed_items(fu, timeout=timeout, limit=max(limit, 30))
            for f in fis:
                items.append(_feed_discovery_item(f, feed_url=fu, fallback_kind="rss", label="The Guardian RSS"))
            items = _dedupe_items(items, max(limit, 200))
    return _dedupe_items(items, limit)


def _discover_npr(site, limit, timeout, log, include_subdomains=True):
    return _discover_feed_and_home(
        site, limit, timeout, ["https://feeds.npr.org/1001/rss.xml"], "https://www.npr.org/",
        r"npr\.org/\d{4}/\d{2}/\d{2}/\d+", "NPR RSS", log, fallback_kind="rss",
    )


def _discover_bbc(site, limit, timeout, log, include_subdomains=True):
    return _discover_feed_and_home(
        site, limit, timeout, ["https://feeds.bbci.co.uk/news/rss.xml"], "https://www.bbc.com/news",
        r"bbc\.(?:co\.uk|com)/news/(?:articles/[a-z0-9]+|[a-z0-9\-]+-\d+|\d{6,})",
        "BBC RSS", log, fallback_kind="rss",
    )


def _discover_skynews(site, limit, timeout, log, include_subdomains=True):
    feeds = ["https://feeds.skynews.com/feeds/rss/home.xml"]
    extra = ["https://feeds.skynews.com/feeds/rss/world.xml", "https://feeds.skynews.com/feeds/rss/us.xml",
             "https://feeds.skynews.com/feeds/rss/uk.xml", "https://feeds.skynews.com/feeds/rss/business.xml",
             "https://feeds.skynews.com/feeds/rss/technology.xml", "https://feeds.skynews.com/feeds/rss/politics.xml",
             "https://feeds.skynews.com/feeds/rss/entertainment.xml", "https://feeds.skynews.com/feeds/rss/sports.xml"]
    all_items: list[dict] = []
    for fu in feeds + extra:
        if len(all_items) >= limit:
            break
        fis = _feed_items(fu, timeout=timeout, limit=max(limit, 30))
        if not fis:
            continue
        if log and fu.endswith("home.xml"):
            log(f"Sky News 官方 RSS 可用：{fu}（{len(fis)} 条）")
        for f in fis:
            parsed = build_feed_parsed({**f, "_fallback_kind": "summary", "_feed_source": fu},
                                       label="Sky News 官方 RSS 摘要")
            all_items.append({
                "url": f["url"], "title": f["title"], "title_hint": f["title"],
                "summary": f["summary"][:500], "published_at": f.get("published_at", ""),
                "feed_url": fu, "prefetched": {"parsed": parsed, "html": parsed["main_html"], "mode_used": "official-rss"},
            })
        all_items = _dedupe_items(all_items, max(limit, 200))
    return _dedupe_items(all_items, limit)


def _discover_aljazeera(site, limit, timeout, log, include_subdomains=True):
    return _discover_feed_and_home(
        site, limit, timeout, ["https://www.aljazeera.com/xml/rss/all.xml"], "https://www.aljazeera.com/",
        r"aljazeera\.com/(?:news|features|opinions|program|video)/20\d{2}/\d{1,2}/\d{1,2}/",
        "Al Jazeera RSS", log, fallback_kind="rss",
    )


# ------------------------------- X / 推特 ---------------------------------

def _make_trend_item(name: str, rank: int, volume: str, search_url: str, fetched_at: str) -> dict:
    title = f"X趋势 · {name}"
    summary = f"X 美国趋势第 {rank} 名" + (f" · 讨论量约 {volume}" if volume else " · 页面未显示讨论量")
    md = (
        "## X 美国趋势\n\n"
        f"- **排名**：第 {rank} 名\n"
        f"- **话题**：**{name}**\n"
        f"- **讨论量**：{volume or '页面未显示'}\n"
        f"- **X 搜索**：[打开 X 搜索]({search_url})\n\n"
        f"> 数据来源：X 美国趋势榜（Trends24 美国区同步，抓取时间 {fetched_at}）。\n"
        "> X 首页需要登录，本条目保存的是趋势话题、排名、讨论量与搜索链接，不是单条推文正文。"
    )
    plain = _md_plain(md)
    main_html = _md_to_html(title, md, search_url)
    parsed = {
        "title": title, "description": summary, "published_at": fetched_at,
        "main_text": plain, "main_md": md, "main_html": main_html, "clean_html": main_html,
        "links": [{"url": search_url, "text": f"X 搜索：{name}"}],
        "attachments": [], "images": [],
        "quality": {"level": "trend", "score": 58,
                    "reason": "X 首页登录墙，已从美国趋势榜提取话题、排名、讨论量与搜索链接"},
    }
    return {
        "url": search_url, "title": title, "title_hint": title, "summary": summary,
        "published_at": fetched_at, "prefetched": {"parsed": parsed, "html": main_html, "mode_used": "trends24"},
    }


def _x_cache_path():
    try:
        d = paths.DATA_DIR / "cache"
        d.mkdir(parents=True, exist_ok=True)
        return d / "x_trends_us.json"
    except Exception:
        return None


def _load_x_cache(max_age_hours: float = 24.0) -> list[dict]:
    p = _x_cache_path()
    if not p or not p.exists():
        return []
    try:
        age = time.time() - p.stat().st_mtime
        if age > max_age_hours * 3600:
            return []
        data = json.loads(p.read_text(encoding="utf-8"))
        # 仅接受 v2 缓存（趋势话题元数据）；旧版缓存的空白趋势卡直接作废
        if not isinstance(data, dict) or data.get("version") != 2:
            return []
        items = data.get("trends") or []
        return [x for x in items if isinstance(x, dict) and x.get("name")] if isinstance(items, list) else []
    except Exception:
        return []


def _save_x_cache(trends: list[dict]) -> None:
    p = _x_cache_path()
    if not p:
        return
    try:
        p.write_text(json.dumps({"version": 2, "updated_at": store.iso(), "trends": trends}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _fetch_trends24_html(timeout: float, log=None) -> str:
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
    }
    last = ""
    for attempt in range(3):
        try:
            r = requests.get("https://trends24.in/united-states/", headers=headers, timeout=max(12, int(timeout or 20)))
            if r.status_code == 200 and "trend-card__list" in (r.text or ""):
                return r.text
            last = f"HTTP {r.status_code} · len={len(r.text or '')}"
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {str(e)[:100]}"
        time.sleep(0.8 * (attempt + 1))
    if log:
        log(f"X 趋势页（Trends24）抓取失败：{last}")
    return ""


def _x_item_from_article(trend: dict, art: dict) -> dict:
    """把一个 X 趋势话题 + 一条相关新闻合并成可抓正文的真实条目。"""
    name = _clean_text(trend.get("name") or "")
    rank = trend.get("rank") or 0
    volume = _clean_text(str(trend.get("volume") or ""))
    search_url = trend.get("search_url") or f"https://x.com/search?q={quote(name)}"
    art_title = _clean_text(art.get("title") or "")
    title = f"X趋势·{name}｜{art_title}"
    trend_ctx = f"X 美国趋势第 {rank} 名" + (f"（讨论量约 {volume}）" if volume else "")
    art_sum = _clean_text(art.get("summary") or "")
    summary = f"{trend_ctx} · 话题：{name}。" + (f"相关报道：{art_sum}" if art_sum else "")
    clean = {
        "title": title, "url": art.get("url") or "", "summary": summary,
        "published_at": art.get("published_at") or trend.get("fetched_at") or "",
        "image": art.get("image") or "",
    }
    item = _feed_discovery_item(clean, feed_url="Bing News RSS", fallback_kind="rss",
                                label=f"X 趋势相关报道 · {trend_ctx}")
    item["title_hint"] = title
    item["x_trend"] = {"name": name, "rank": rank, "volume": volume, "search_url": search_url,
                       "trend_fetched_at": trend.get("fetched_at") or ""}
    return item


def _discover_x(site, limit, timeout, log, include_subdomains=True):
    url = "https://trends24.in/united-states/"
    html_text = _fetch_trends24_html(timeout, log)
    trends: list[dict] = []
    if html_text:
        soup = BeautifulSoup(html_text, "lxml")
        ol = None
        for cand in soup.select("ol.trend-card__list"):
            if cand.find("li"):
                ol = cand
                break
        if ol is not None:
            fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            for li in ol.find_all("li", recursive=False):
                a = li.select_one(".trend-link")
                name = _clean_text(a.get_text(" ", strip=True)) if a else ""
                if not name:
                    name = _clean_text(li.get_text(" ", strip=True))
                full = _clean_text(li.get_text(" ", strip=True))
                volume = ""
                if full.startswith(name):
                    volume = full[len(name):].strip()
                elif name in full:
                    volume = full.replace(name, "", 1).strip()
                href = ""
                if a is not None and a.get("href"):
                    href = urljoin(url, a.get("href"))
                    href = href.replace("https://twitter.com/", "https://x.com/").replace("http://twitter.com/", "https://x.com/")
                    href = href.replace("https://www.twitter.com/", "https://x.com/")
                if not href:
                    href = f"https://x.com/search?q={quote(name)}"
                trends.append({"name": name, "rank": len(trends) + 1, "volume": volume,
                               "search_url": href, "fetched_at": fetched_at})
                if len(trends) >= 50:
                    break
    if trends:
        _save_x_cache(trends)
        if log:
            log(f"X 美国趋势榜解析成功：{len(trends)} 条话题（已缓存，断线时自动复用）")
    else:
        trends = _load_x_cache()
        if trends and log:
            log(f"X 趋势页暂时不可用，改用最近缓存的美国趋势榜（{len(trends)} 条）")
    if not trends:
        if log:
            log("X 趋势页与缓存都没有数据，改用 Bing News RSS 的最新 Twitter/X 资讯兜底")
        return _discover_bing_news("X Twitter trending", limit, timeout, log)

    # 关键改动：不再输出只有排名/链接的空白趋势卡；每个趋势话题匹配真实新闻报道，抓取新闻正文
    news_items: list[dict] = []
    for tr in trends[: max(1, int(limit or 1))]:
        if len(news_items) >= limit:
            break
        arts = _bing_news_articles(tr["name"], 1, timeout=max(8, min(20, int(timeout or 20))))
        if not arts:
            continue
        news_items.append(_x_item_from_article(tr, arts[0]))
    if news_items:
        if log:
            log(f"X 趋势已匹配真实报道：{len(news_items)} 篇（覆盖 {len({x['x_trend']['name'] for x in news_items})} 个趋势话题），逐篇抓取新闻正文、图片并翻译")
        return news_items[:limit]
    if log:
        log("X 趋势话题暂未匹配到相关新闻报道，改用 Bing News RSS 的最新 Twitter/X 资讯兜底")
    return _discover_bing_news("X Twitter trending", limit, timeout, log)


# ------------------------------- YouTube ----------------------------------

def _ytdlp_cmd() -> list[str] | None:
    exe = paths.ROOT / ".venv" / "Scripts" / "yt-dlp.exe"
    if exe.is_file():
        return [str(exe)]
    exe2 = paths.ROOT / ".venv" / "bin" / "yt-dlp"
    if exe2.is_file():
        return [str(exe2)]
    found = shutil.which("yt-dlp")
    if found:
        return [found]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except Exception:
        return None


def _video_fallback_parsed(title: str, url: str, channel: str, duration, views, description: str = "") -> dict:
    parts = ["### 视频信息\n"]
    if channel:
        parts.append(f"- **频道 / 作者**：{channel}")
    if duration:
        try:
            parts.append(f"- **时长**：{int(float(duration))} 秒")
        except Exception:
            parts.append(f"- **时长**：{duration}")
    if views:
        parts.append(f"- **播放量**：{views}")
    md = "\n".join(parts)
    if description:
        md += f"\n\n### 视频简介\n\n{description[:3000]}"
    md += f"\n\n> 原视频链接：{url}"
    plain = _md_plain(md)
    html = _md_to_html(title, md, url)
    return {
        "title": title or "YouTube 视频", "description": _clean_text(description)[:400], "published_at": "",
        "main_text": plain, "main_md": md, "main_html": html, "clean_html": html,
        "links": [{"url": url, "text": title or "YouTube 视频"}], "attachments": [], "images": [],
        "quality": {"level": "feed", "score": 55, "reason": "YouTube 视频页抓取失败，已用 yt-dlp 返回的视频元数据作为摘要"},
    }


def _discover_youtube(site, limit, timeout, log, include_subdomains=True):
    cmd = _ytdlp_cmd()
    if not cmd:
        if log:
            log("未找到 yt-dlp，无法执行 YouTube 专属解析")
        return []
    site_url = site.get("url") or "https://www.youtube.com/"
    path = urlsplit(site_url).path or "/"
    # 用户直接填了某个视频/Shorts：只抓这一条
    if "/watch" in path or path.startswith("/shorts/"):
        if log:
            log("YouTube 专属解析：检测到单个视频地址，直接抓取视频页")
        return [{"url": site_url, "title": "", "title_hint": "", "summary": "", "published_at": ""}]
    # 频道 / 播放列表 / 搜索结果：直接交给 yt-dlp 列条目
    if ("/@" in path or path.startswith("/channel/") or path.startswith("/playlist") or path.startswith("/c/")):
        target = site_url
    else:
        target = f"ytsearch{min(max(limit, 1), 50)}:trending"
    args = cmd + ["--flat-playlist", "-J", "--no-warnings", "--socket-timeout", "15", target]
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=100,
                           env={**__import__("os").environ, "PYTHONUTF8": "1"})
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"yt-dlp 执行异常：{str(e)[:120]}")
        return []
    if r.returncode != 0:
        if log:
            log(f"yt-dlp 失败：{(r.stderr or '').strip()[:160]}")
        return []
    try:
        data = json.loads(r.stdout or "{}")
    except Exception:
        if log:
            log("yt-dlp 输出无法解析为 JSON")
        return []
    entries = data.get("entries") or []
    out: list[dict] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        vid = e.get("id") or ""
        url = e.get("url") or e.get("webpage_url") or ""
        if vid and not str(url).startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid}"
        elif vid and "youtube.com/watch" not in str(url):
            url = f"https://www.youtube.com/watch?v={vid}"
        if not str(url).startswith("http"):
            continue
        title = _clean_text(e.get("title") or "")
        channel = _clean_text(e.get("channel") or e.get("uploader") or e.get("creator") or "")
        duration = e.get("duration")
        views = e.get("view_count") or e.get("concurrent_view_count")
        summary = "YouTube 视频" + (f" · 频道：{channel}" if channel else "") + (f" · 时长：{int(duration)} 秒" if isinstance(duration, (int, float)) else "") + (f" · 播放：{views}" if views else "")
        fb = _video_fallback_parsed(title, url, channel, duration, views, e.get("description") or "")
        out.append({
            "url": url, "title": title, "title_hint": title, "summary": summary,
            "published_at": "", "feed_fallback": fb,
        })
        if len(out) >= limit:
            break
    if log:
        log(f"YouTube 专属解析：yt-dlp 找到 {len(out)} 个真实视频（来源：{target}）")
    return out


# ------------------------------- TikTok -----------------------------------

def _fmt_num(n) -> str:
    try:
        v = int(n)
        return f"{v:,}"
    except Exception:
        return str(n or "0")


def _tiktok_item(v: dict, fetched_at: str) -> dict | None:
    if not isinstance(v, dict):
        return None
    vid = str(v.get("video_id") or v.get("id") or "").strip()
    author = v.get("author") if isinstance(v.get("author"), dict) else {}
    uid = _clean_text(author.get("unique_id") or v.get("author_unique_id") or "")
    nick = _clean_text(author.get("nickname") or uid)
    desc = _clean_text(v.get("content_desc") or v.get("title") or "")

    # 图文帖子：images 字段是图片列表；此时 play/music 指向背景音乐（audio_mpeg），不能当成视频
    photos: list[str] = []
    raw_imgs = v.get("images")
    if isinstance(raw_imgs, list):
        for im in raw_imgs:
            u = im.get("url") if isinstance(im, dict) else im
            u = _abs_tikwm(str(u or ""))
            if u and u not in photos:
                photos.append(u)
    elif isinstance(raw_imgs, dict):
        for im in raw_imgs.get("url_list") or []:
            u = _abs_tikwm(str(im or ""))
            if u and u not in photos:
                photos.append(u)
    is_photo = bool(photos)

    play = _abs_tikwm(v.get("play") or v.get("wmplay") or "")
    wmplay = _abs_tikwm(v.get("wmplay") or "")
    if "mime_type=audio" in play.lower():
        if wmplay and "mime_type=audio" not in wmplay.lower():
            play = wmplay
        else:
            play = ""
    cover = _abs_tikwm(v.get("cover") or v.get("origin_cover") or v.get("ai_dynamic_cover") or "")
    page_url = (f"https://www.tiktok.com/@{uid}/{'photo' if is_photo else 'video'}/{vid}"
                if (uid and vid) else (v.get("share_url") or ""))
    music = v.get("music_info") or v.get("music") or {}
    if isinstance(music, dict):
        music_txt = " - ".join([x for x in (_clean_text(music.get("title") or ""), _clean_text(music.get("author") or "")) if x])
    else:
        music_txt = _clean_text(str(music)) if not str(music or "").lower().startswith(("http://", "https://")) else ""
    try:
        ts = int(v.get("create_time") or 0)
        pub = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts > 0 else ""
    except Exception:
        pub = ""
    try:
        dur = int(float(v.get("duration") or 0) / 1000.0) if float(v.get("duration") or 0) > 1000 else int(float(v.get("duration") or 0))
    except Exception:
        dur = 0
    plays = _fmt_num(v.get("play_count"))
    likes = _fmt_num(v.get("digg_count"))
    comments = _fmt_num(v.get("comment_count"))
    shares = _fmt_num(v.get("share_count"))
    kind_txt = "图文帖子" if is_photo else "视频"
    title = desc[:80] if desc else (f"TikTok @{uid} {kind_txt}" if uid else f"TikTok {kind_txt} {vid}")
    summary = f"TikTok {kind_txt} · @{uid}（{nick}）· 播放 {plays} · 点赞 {likes} · 评论 {comments} · 时长 {dur} 秒"
    lines = ["## 视频信息\n" if not is_photo else "## 图文帖子信息\n"]
    if uid or nick:
        lines.append(f"- **创作者**：{nick}（@{uid}）")
    if pub:
        lines.append(f"- **发布时间**：{pub}")
    if is_photo:
        lines.append(f"- **类型**：图文帖子（{len(photos)} 张图片）")
    elif dur:
        lines.append(f"- **时长**：{dur} 秒")
    lines.append(f"- **播放 / 点赞 / 评论 / 分享**：{plays} / {likes} / {comments} / {shares}")
    if music_txt:
        lines.append(f"- **音乐**：{music_txt}")
    if page_url:
        lines.append(f"- **原帖**：[打开 TikTok]({page_url})")
    if photos:
        lines.append(f"- **图片文件**：共 {len(photos[:12])} 张，已附在「原版/图片」中")
    elif play:
        lines.append("- **视频文件**：已附在「原版/附件」中（公开数据接口返回的下载地址）")
    lines.append("\n" + ("## 图文文案\n" if is_photo else "## 视频文案\n"))
    lines.append(desc or "（该帖子没有文字文案）")
    md = "\n".join(lines)
    plain = _md_plain(md)
    main_html = _md_to_html(title, md, page_url)
    parsed = {
        "title": title, "description": summary, "published_at": pub,
        "main_text": plain, "main_md": md, "main_html": main_html, "clean_html": main_html,
        "links": [{"url": page_url, "text": title}] if page_url else [],
        "attachments": ([] if is_photo else ([{"url": play, "kind": "视频", "text": "TikTok 视频"}] if play else [])),
        "images": (photos[:12] if is_photo else ([cover] if cover else [])),
        "quality": {"level": "video", "score": 82,
                    "reason": ("TikTok 专属接口：已提取图文帖子文案、作者、互动数据与图片" if is_photo else
                               "TikTok 专属接口：已提取视频文案、作者、互动数据、封面与视频文件")},
    }
    return {
        "url": page_url or (play or "https://www.tiktok.com/"), "title": title, "title_hint": title,
        "summary": summary, "published_at": pub,
        "prefetched": {"parsed": parsed, "html": main_html, "mode_used": "tikwm-api"},
    }


def _discover_tiktok(site, limit, timeout, log, include_subdomains=True):
    api = f"https://www.tikwm.com/api/feed/list?region=US&count={min(max(limit, 1), 100)}"
    data = []
    try:
        r = scraper.quick_fetch_text(api, timeout=max(20, int(timeout or 20)))
        d = json.loads(r.get("text") or "{}")
        if int(d.get("code", 1) or 0) == 0:
            raw = d.get("data")
            if isinstance(raw, list):
                data = raw
            elif isinstance(raw, dict):
                data = raw.get("list") or raw.get("videos") or raw.get("data") or []
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"TikTok 公开数据接口失败：{str(e)[:120]}")
        data = []
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    out = []
    seen = set()
    for v in data:
        it = _tiktok_item(v, fetched_at)
        if not it or it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append(it)
        if len(out) >= limit:
            break
    if not out:
        if log:
            log("TikTok 公开数据接口没有返回视频，改用 Bing News RSS 的 TikTok 最新资讯兜底")
        return _discover_bing_news("TikTok", limit, timeout, log)
    if log:
        log(f"TikTok 专属接口返回 {len(data)} 条，整理出 {len(out)} 个视频（含文案/作者/互动数据/视频地址）")
    return out


# ----------------------------- Instagram ---------------------------------

def _unwrap_bing_url(u: str) -> str:
    try:
        if "bing.com/news/apiclick" in (u or "") or "bing.com/news/api/click" in (u or ""):
            qs = parse_qs(urlsplit(u).query)
            target = (qs.get("url") or [""])[0]
            if target:
                return _clean_url(target)
    except Exception:
        pass
    return _clean_url(u)


def _discover_bing_news(query: str, limit: int, timeout: float, log=None) -> list[dict]:
    rss = "https://www.bing.com/news/search?" + urlencode({
        "q": query, "format": "RSS", "setlang": "en-US", "cc": "US",
    })
    fis = _feed_items(rss, timeout=timeout, limit=max(limit, 30))
    # 按发布时间从新到旧排，保证「最新资讯」优先
    def _pub_ts(f: dict) -> float:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(f.get("published_at") or "")
            return dt.timestamp() if dt else 0.0
        except Exception:
            return 0.0
    fis = sorted(fis, key=_pub_ts, reverse=True)
    out = []
    for f in fis:
        f["url"] = _unwrap_bing_url(f.get("url") or "")
        if not f["url"]:
            continue
        out.append(_feed_discovery_item(f, feed_url=rss, fallback_kind="rss", label="Bing News RSS"))
        if len(out) >= limit:
            break
    if log and out:
        log(f"Bing News RSS 发现 {len(out)} 条相关资讯：{query}")
    return _dedupe_items(out, limit)


def _discover_instagram(site, limit, timeout, log, include_subdomains=True):
    # 先看用户是否配置了 cookies.txt；有登录态时尝试直接抓 Instagram 首页帖子链接
    try:
        from . import downloader
        has_cookies = bool(downloader.cookie_file_path())
    except Exception:
        has_cookies = False
    if has_cookies:
        try:
            p = scraper.fetch_page(site.get("url") or "https://www.instagram.com/", mode="browser", timeout=max(30, int(timeout or 25)))
            if p.get("ok"):
                soup = BeautifulSoup(p.get("html") or "", "lxml")
                found, seen = [], set()
                for a in soup.select('a[href*="/p/"], a[href*="/reel/"]'):
                    u = _clean_url(a.get("href") or "", p.get("url") or "https://www.instagram.com/")
                    if not u or u in seen:
                        continue
                    seen.add(u)
                    title = _clean_text(a.get_text(" ", strip=True))
                    found.append({"url": u, "title": title if len(title) >= 8 else "", "title_hint": title if len(title) >= 8 else "",
                                  "summary": "", "published_at": "", "mode": "browser"})
                    if len(found) >= limit:
                        break
                if found:
                    if log:
                        log(f"Instagram 登录态抓取：发现 {len(found)} 条帖子链接")
                    return found
        except Exception:
            pass
    if log:
        log("Instagram 首页需要登录且公开接口限流，改用 Bing News RSS 抓取 Instagram 最新资讯（原文页面自动抽正文）")
    return _discover_bing_news("Instagram", limit, timeout, log)


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------

_DISCOVERERS = {
    "ithome": _discover_ithome,
    "sspai": _discover_sspai,
    "36kr": _discover_36kr,
    "thepaper": _discover_thepaper,
    "x": _discover_x,
    "youtube": _discover_youtube,
    "instagram": _discover_instagram,
    "bbc": _discover_bbc,
    "guardian": _discover_guardian,
    "npr": _discover_npr,
    "skynews": _discover_skynews,
    "aljazeera": _discover_aljazeera,
    "tiktok": _discover_tiktok,
}


def discover(site: dict, max_pages: int = 3, include_subdomains: bool = True, timeout: float = 25, log=None) -> list[dict]:
    prof = profile_for_url(site.get("url", ""))
    if not prof:
        return []
    fn = _DISCOVERERS.get(prof["id"])
    if not fn:
        return []
    limit = max(1, int(max_pages or 1))
    try:
        items = fn(site, limit, timeout, log or (lambda m: None), include_subdomains=include_subdomains) or []
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"专属解析失败（{prof['label']}）：{type(e).__name__}: {str(e)[:160]}")
        return []
    items = _dedupe_items(items, limit)
    if log:
        log(f"专属解析策略：{prof['label']} —— {prof['strategy']}")
        log(f"专属发现结果：{len(items)} 条待采集（上限 {limit}）")
    return items