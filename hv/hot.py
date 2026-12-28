from __future__ import annotations

import html
import json
import re
import time
from urllib.parse import parse_qs, quote, urljoin, urlparse

from bs4 import BeautifulSoup

from . import scraper


def _get(url: str, headers: dict | None = None, timeout: int = 20, retries: int = 2):
    """GET helper with a short backoff for 429 rate limits on public RSS/API endpoints."""
    last = None
    for attempt in range(retries + 1):
        try:
            return scraper.quick_fetch_text(url, timeout=timeout, headers=headers)
        except Exception as e:  # noqa: BLE001
            last = e
            msg = str(e).lower()
            if attempt < retries and ("429" in msg or "too many requests" in msg or "timeout" in msg):
                time.sleep(1.2 * (attempt + 1))
                continue
            raise
    raise last  # pragma: no cover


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


def _parse_roblox(url: str, limit: int) -> list:
    if "sessionId=" not in url:
        url += ("&" if "?" in url else "?") + "sessionId=hotvault"
    r = _get(url, headers={"Accept": "application/json", "Referer": "https://www.roblox.com/"})
    data = json.loads(r["text"])
    sorts = data.get("sorts") or []
    pref = sorted(sorts, key=lambda s: 0 if str(s.get("sortId", "")).startswith(("Top_Trending", "TopPlayingNow", "UpAndComing")) else 1)
    items, seen = [], set()
    for s in pref:
        sort_name = s.get("sortDisplayName") or s.get("sortId") or "Roblox 热门"
        for g in s.get("games") or []:
            name = (g.get("name") or "").strip()
            pid = g.get("rootPlaceId") or g.get("universeId")
            if not name or not pid or str(pid) in seen:
                continue
            seen.add(str(pid))
            pc = g.get("playerCount") or 0
            items.append({
                "title": name,
                "url": f"https://www.roblox.com/games/{pid}",
                "hot": f"{pc} 人在线" if pc else sort_name,
                "summary": f"Roblox · {sort_name}",
            })
            if len(items) >= limit:
                return items
    return items


def _parse_steam(url: str, limit: int) -> list:
    # Steam Store API uses a certificate chain that Python requests rejects on some Windows setups.
    import requests
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
               "Accept": "application/json", "Accept-Language": "en-US,en;q=0.9"}
    resp = requests.get(url, headers=headers, timeout=20, verify=False)
    resp.raise_for_status()
    data = resp.json()
    items, seen = [], set()
    groups = (("top_sellers", "Steam 热销"), ("new_releases", "Steam 新品"), ("specials", "Steam 特惠"), ("coming_soon", "Steam 即将推出"))
    for key, label in groups:
        block = data.get(key) or {}
        for it in block.get("items") or []:
            iid = it.get("id")
            name = (it.get("name") or "").strip()
            if not iid or not name or str(iid) in seen:
                continue
            seen.add(str(iid))
            extra = label
            if it.get("discount_percent"):
                extra += f" · -{it['discount_percent']}%"
            elif it.get("final"):
                extra += f" · {it['final'] / 100:.2f}"
            items.append({
                "title": name,
                "url": f"https://store.steampowered.com/app/{iid}/",
                "hot": label,
                "summary": f"Steam · {extra}",
            })
            if len(items) >= limit:
                return items
    return items


def _parse_netflix(url: str, limit: int) -> list:
    r = _get(url, headers={"Accept": "text/html,application/xhtml+xml"})
    soup = BeautifulSoup(r["text"], "lxml")
    base = r.get("url") or url
    items, seen = [], set()
    candidates = []
    for a in soup.select('a[href*="/tudum/"]'):
        href = urljoin(base, a.get("href") or "")
        path = urlparse(href).path
        if not re.search(r"/tudum/(articles|features|videos|topics|collections)/", path):
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        if len(title) < 4:
            title = html.unescape(path.rstrip("/").split("/")[-1].replace("-", " ").title())
        if len(title) < 4 or href in seen:
            continue
        seen.add(href)
        rank = 0 if re.search(r"/tudum/(articles|features|videos)/", path) else 1
        candidates.append((rank, title[:180], href))
    candidates.sort(key=lambda x: x[0])
    for _, title, href in candidates:
        items.append({"title": title, "url": href, "hot": "Netflix Tudum", "summary": "Netflix 官方内容站 Tudum"})
        if len(items) >= limit:
            break
    return items


def _parse_dailymotion(url: str, limit: int) -> list:
    r = _get(url, headers={"Accept": "application/json"})
    data = json.loads(r["text"])
    items = []
    for row in data.get("list") or []:
        title = html.unescape((row.get("title") or "").strip())
        link = row.get("url") or ""
        if not title or not link:
            continue
        items.append({"title": title, "url": link, "hot": "Dailymotion 热门", "summary": "Dailymotion 视频"})
        if len(items) >= limit:
            break
    return items


def _parse_wattpad(url: str, limit: int) -> list:
    r = _get(url, headers={"Accept": "application/json, text/plain"})
    text = r["text"]
    # Wattpad api/v3 returns a PHP-array rendering for some endpoints instead of JSON.
    try:
        data = json.loads(text)
        rows = data.get("stories") or data.get("items") or []
        items = []
        for row in rows:
            title = html.unescape((row.get("title") or "").strip())
            link = row.get("url") or row.get("story_url") or ""
            if title and link:
                items.append({"title": title, "url": link, "hot": "Wattpad 热门", "summary": "Wattpad 热门故事"})
                if len(items) >= limit:
                    break
        if items:
            return items
    except Exception:
        pass
    titles = re.findall(r"""['"]title['"]\s*=>\s*'((?:[^'\\]|\\.)*)'""", text)
    urls = re.findall(r"""['"]url['"]\s*=>\s*'((?:[^'\\]|\\.)*)'""", text)
    items, seen = [], set()
    for raw_title, raw_url in zip(titles, urls):
        title = re.sub(r"\\(['\"\\])", r"\1", raw_title)
        link = re.sub(r"\\(['\"\\])", r"\1", raw_url)
        title = html.unescape(title).strip()
        if not title or not link or link in seen:
            continue
        seen.add(link)
        items.append({"title": title, "url": link, "hot": "Wattpad 热门", "summary": "Wattpad 热门故事"})
        if len(items) >= limit:
            break
    return items


def _parse_issuu(url: str, limit: int) -> list:
    r = _get(url, headers={"Accept": "text/html"})
    soup = BeautifulSoup(r["text"], "lxml")
    base = r.get("url") or url
    items, seen = [], set()
    for a in soup.select('a[href*="/docs/"]'):
        href = urljoin(base, a.get("href") or "")
        if href in seen:
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        if len(title) < 3:
            slug = urlparse(href).path.split("/docs/")[0].strip("/").split("/")[-1]
            title = slug.replace("-", " ").replace("_", " ").strip()
        if len(title) < 3:
            continue
        seen.add(href)
        items.append({"title": title[:180], "url": href, "hot": "Issuu 趋势", "summary": "Issuu 出版物"})
        if len(items) >= limit:
            break
    return items


def _parse_stackexchange(url: str, limit: int) -> list:
    r = _get(url, headers={"Accept": "application/json"})
    data = json.loads(r["text"])
    items = []
    for row in data.get("items") or []:
        title = html.unescape((row.get("title") or "").strip())
        link = row.get("link") or (f"https://stackoverflow.com/q/{row.get('question_id')}" if row.get("question_id") else "")
        if not title or not link:
            continue
        score = row.get("score") or 0
        ans = row.get("answer_count") or 0
        tags = "、".join(row.get("tags") or [])
        items.append({
            "title": title, "url": link,
            "hot": f"{score} 赞 · {ans} 回答",
            "summary": ("Stack Exchange · " + tags) if tags else "Stack Exchange 热门问题",
        })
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
        # Bing News RSS wraps article links in apiclick.aspx?...&url=<real-url>; unwrap for cleaner page fetches.
        if "bing.com/news/apiclick" in link:
            try:
                real = parse_qs(urlparse(link).query).get("url")
                if real and real[0].startswith(("http://", "https://")):
                    link = real[0]
            except Exception:
                pass
        desc_tag = n.find("description") or n.find("summary") or n.find("content")
        desc = _strip_html(desc_tag.get_text(" ", strip=True))[:200] if desc_tag else ""
        date_tag = n.find("pubDate") or n.find("published") or n.find("updated")
        items.append({"title": html.unescape(title), "url": link, "hot": (date_tag.get_text(strip=True) if date_tag else ""), "summary": desc})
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
        if kind == "roblox":
            return _parse_roblox(url, limit)
        if kind == "steam":
            return _parse_steam(url, limit)
        if kind == "netflix":
            return _parse_netflix(url, limit)
        if kind == "dailymotion":
            return _parse_dailymotion(url, limit)
        if kind == "wattpad":
            return _parse_wattpad(url, limit)
        if kind == "issuu":
            return _parse_issuu(url, limit)
        if kind == "stackexchange":
            return _parse_stackexchange(url, limit)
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