from __future__ import annotations

import json
import re
from urllib.parse import quote, urljoin, urlparse

from bs4 import BeautifulSoup

from . import scraper


def _get(url: str, headers: dict | None = None, timeout: int = 20):
    return scraper.quick_fetch_text(url, timeout=timeout, headers=headers)


def _strip_html(s: str) -> str:
    s = s or ""
    try:
        return " ".join(BeautifulSoup(s, "lxml").get_text(" ", strip=True).split())
    except Exception:
        return re.sub(r"<[^>]+>", " ", s).strip()


def _parse_weibo(url: str, limit: int) -> list:
    r = _get(url, headers={"Referer": "https://weibo.com/", "Accept": "application/json"})
    data = r.get("json") if isinstance(r.get("json"), dict) else json.loads(r["text"])
    rows = (data.get("data") or {}).get("realtime") or []
    items = []
    for row in rows:
        word = row.get("word") or row.get("note") or ""
        if not word or row.get("is_ad"):
            continue
        q = row.get("word_scheme") or f"#{word}#"
        items.append({"title": word, "url": "https://s.weibo.com/weibo?q=" + quote(q),
                      "hot": str(row.get("num") or row.get("raw_hot") or ""), "summary": ""})
        if len(items) >= limit:
            break
    return items


def _parse_zhihu(url: str, limit: int) -> list:
    r = _get(url, headers={"Referer": "https://www.zhihu.com/", "Accept": "application/json"})
    data = r.get("json") if isinstance(r.get("json"), dict) else json.loads(r["text"])
    items = []
    for row in data.get("data") or []:
        tgt = row.get("target") or {}
        title = tgt.get("title") or ""
        qid = tgt.get("id")
        link = tgt.get("url") or ""
        if "api.zhihu.com/questions/" in link:
            link = f"https://www.zhihu.com/question/{link.rstrip('/').split('/')[-1]}"
        elif qid and not link:
            link = f"https://www.zhihu.com/question/{qid}"
        if not title:
            continue
        items.append({"title": title, "url": link, "hot": str(row.get("detail_text") or ""), "summary": (tgt.get("excerpt") or "")[:200]})
        if len(items) >= limit:
            break
    return items


def _parse_baidu(url: str, limit: int) -> list:
    r = _get(url)
    text = r["text"]
    m = re.search(r"<!--s-data:(.*?)-->", text, re.S)
    if m:
        try:
            data = json.loads(m.group(1))
            cards = data.get("data", {}).get("cards") or []
            content = []
            for c in cards:
                content.extend(c.get("content") or [])
            items = []
            for row in content:
                title = (row.get("word") or row.get("query") or "").strip()
                if not title:
                    continue
                items.append({"title": title, "url": row.get("url") or row.get("rawUrl") or "",
                              "hot": str(row.get("hotScore") or ""), "summary": (row.get("desc") or "")[:200]})
                if len(items) >= limit:
                    break
            if items:
                return items
        except Exception:
            pass
    soup = BeautifulSoup(text, "lxml")
    items = []
    for a in soup.select("a[href]"):
        t = " ".join(a.get_text(" ", strip=True).split())
        if len(t) >= 4 and "baidu.com/s?wd=" in (a.get("href") or ""):
            items.append({"title": t, "url": urljoin(url, a["href"]), "hot": "", "summary": ""})
        if len(items) >= limit:
            break
    return items


def _parse_bilibili(url: str, limit: int) -> list:
    r = _get(url, headers={"Referer": "https://www.bilibili.com/", "Accept": "application/json"})
    data = r.get("json") if isinstance(r.get("json"), dict) else json.loads(r["text"])
    items = []
    for row in (data.get("data") or {}).get("list") or []:
        bvid = row.get("bvid") or ""
        link = row.get("short_link_v2") or (f"https://www.bilibili.com/video/{bvid}" if bvid else "")
        title = row.get("title") or ""
        if not title or not link:
            continue
        stat = row.get("stat") or {}
        items.append({"title": title, "url": link, "hot": str(stat.get("view") or ""),
                      "summary": (row.get("desc") or "")[:200], "extra": {"author": (row.get("owner") or {}).get("name", ""), "kind": "video"}})
        if len(items) >= limit:
            break
    return items


def _parse_toutiao(url: str, limit: int) -> list:
    r = _get(url, headers={"Referer": "https://www.toutiao.com/", "Accept": "application/json"})
    data = r.get("json") if isinstance(r.get("json"), dict) else json.loads(r["text"])
    items = []
    for row in data.get("data") or []:
        title = row.get("Title") or ""
        link = row.get("Url") or ""
        if not title or not link:
            continue
        items.append({"title": title, "url": link, "hot": str(row.get("HotValue") or ""), "summary": ""})
        if len(items) >= limit:
            break
    return items


def _parse_rss_bytes(content: bytes, limit: int) -> list:
    soup = BeautifulSoup(content, "xml")
    nodes = soup.find_all("item") or soup.find_all("entry")
    items = []
    for n in nodes:
        title = (n.find("title").get_text(strip=True) if n.find("title") else "")
        link = ""
        link_tag = n.find("link")
        if link_tag is not None:
            link = link_tag.get("href") or link_tag.get_text(strip=True) or ""
            if not link:
                l2 = n.find("link", rel="alternate") if hasattr(n, "find") else None
                link = l2.get("href") if l2 else ""
        if not link:
            for a in n.find_all("a"):
                if a.get("href"):
                    link = a["href"]
                    break
        if not title or not link:
            continue
        desc_tag = n.find("description") or n.find("summary") or n.find("content")
        desc = _strip_html(desc_tag.get_text(" ", strip=True))[:200] if desc_tag else ""
        date_tag = n.find("pubDate") or n.find("published") or n.find("updated")
        items.append({"title": title, "url": link, "hot": (date_tag.get_text(strip=True) if date_tag else ""), "summary": desc})
        if len(items) >= limit:
            break
    return items


def _parse_generic(content: bytes, text: str, base_url: str, limit: int, source: dict) -> list:
    # JSON heuristic
    data = None
    try:
        data = json.loads(text)
    except Exception:
        data = None
    if data is not None:
        rows = []
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            for k in ("data", "items", "list", "result", "articles", "news", "hotList", "realtime"):
                v = data.get(k)
                if isinstance(v, list) and v:
                    rows = v
                    break
                if isinstance(v, dict):
                    for kk in ("list", "items", "data", "realtime"):
                        if isinstance(v.get(kk), list):
                            rows = v[kk]
                            break
                if rows:
                    break
        items = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = next((str(row.get(k)) for k in ("title", "word", "name", "Title", "question", "query") if row.get(k)), "")
            link = next((str(row.get(k)) for k in ("url", "link", "Url", "href", "short_link_v2", "mobileUrl") if row.get(k)), "")
            if not title:
                continue
            link = urljoin(base_url, link) if link else ""
            hot = next((str(row.get(k)) for k in ("hot", "num", "hotScore", "HotValue", "heat", "score", "view") if row.get(k)), "")
            items.append({"title": title, "url": link, "hot": hot, "summary": ""})
            if len(items) >= limit:
                break
        if items:
            return items
    # HTML heuristic
    try:
        soup = BeautifulSoup(text, "lxml")
        sel = source.get("item_selector") or "a[href]"
        nodes = soup.select(sel)
        items, seen = [], set()
        for n in nodes:
            a = n if n.name == "a" else n.find("a")
            if not a or not a.get("href"):
                continue
            title = " ".join(a.get_text(" ", strip=True).split())
            if len(title) < 6 or title in seen:
                continue
            seen.add(title)
            items.append({"title": title, "url": urljoin(base_url, a["href"]), "hot": "", "summary": ""})
            if len(items) >= limit:
                break
        if items:
            return items
    except Exception:
        pass
    # last resort: RSS/Atom
    try:
        return _parse_rss_bytes(content, limit)
    except Exception:
        return []


def fetch_hot_items(source: dict, limit: int | None = None) -> list:
    """Fetch and parse the hot list of one source. Raises RuntimeError on network failure."""
    kind = (source.get("kind") or "auto").lower()
    limit = int(limit or source.get("max_items") or 10)
    url = source.get("url") or ""
    if not url:
        raise RuntimeError("热点源未配置 URL")
    try:
        if kind == "weibo":
            return _parse_weibo(url, limit)
        if kind == "zhihu":
            return _parse_zhihu(url, limit)
        if kind == "baidu":
            return _parse_baidu(url, limit)
        if kind == "bilibili":
            return _parse_bilibili(url, limit)
        if kind == "toutiao":
            return _parse_toutiao(url, limit)
        if kind == "rss":
            r = _get(url)
            return _parse_rss_bytes(r["content"], limit)
        r = _get(url)
        return _parse_generic(r["content"], r["text"], r["url"] or url, limit, source)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"热点源解析失败: {type(e).__name__}: {str(e)[:160]}") from e


def fetch_all_sources() -> list:
    out = []
    for s in __import__("hv.store", fromlist=["load_hot_sources"]).load_hot_sources():
        out.append({"id": s["id"], "name": s["name"], "kind": s.get("kind", "auto"), "url": s.get("url", ""), "enabled": bool(s.get("enabled", True))})
    return out