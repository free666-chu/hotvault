from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import paths

TZ = timezone(timedelta(hours=8))
_LOCK = threading.RLock()


def now() -> datetime:
    return datetime.now(TZ)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).isoformat(timespec="seconds")


def today_str() -> str:
    return now().strftime("%Y-%m-%d")


def read_json(path: Path, default):
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return copy.deepcopy(default)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:10]}"


DEFAULT_SETTINGS = {
    "llm": {
        "api_key": "",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
    },
    "translate": {
        "enabled": True,
        "model": "argos-offline",
        "dst_lang": "中文",
        "src_lang": "Auto",
        "translate_html": True,
        "max_file_mb": 40,
    },
    "crawl": {
        "max_sites_per_run": 3,
        "default_max_pages": 4,
        "request_timeout": 25,
        "max_attachment_mb": 80,
        "max_images": 12,
        "default_mode": "auto",
        "use_archivebox": False,
        "download_attachments": True,
        "cookies_file": "",
        "cookies_from_browser": "",
        "browser_wait_ms": 1500,
    },
    "hot": {
        "default_max_items": 5,
    },
}


def deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict:
    with _LOCK:
        return deep_merge(DEFAULT_SETTINGS, read_json(paths.SETTINGS_FILE, {}))


def save_settings(new_settings: dict) -> dict:
    with _LOCK:
        merged = deep_merge(load_settings(), new_settings or {})
        write_json(paths.SETTINGS_FILE, merged)
        return merged


DEFAULT_CATEGORIES = [
    {"id": "cat_tech", "name": "科技", "description": "人工智能、芯片、互联网、数码产品、软件与开源、前沿科学", "keywords": ["AI", "人工智能", "大模型", "芯片", "半导体", "手机", "苹果", "华为", "小米", "英伟达", "微软", "谷歌", "OpenAI", "DeepSeek", "互联网", "软件", "开源", "算力", "机器人", "算法", "操作系统"], "exclude_keywords": [], "resource_types": ["文本", "图片", "PDF", "Word", "Excel", "字幕", "音频", "视频"], "min_words": 60},
    {"id": "cat_finance", "name": "财经", "description": "宏观经济、金融市场、公司财报、投资与商业", "keywords": ["财经", "股市", "A股", "基金", "央行", "利率", "汇率", "财报", "营收", "融资", "IPO", "经济", "金融", "投资", "银行", "证券", "债券"], "exclude_keywords": [], "resource_types": ["文本", "图片", "PDF", "Excel"], "min_words": 60},
    {"id": "cat_society", "name": "社会", "description": "社会民生、公共事件、法治与城市生活", "keywords": ["社会", "警方", "通报", "市民", "网友", "民生", "法院", "检察", "应急", "救援", "交通", "城管", "社区"], "exclude_keywords": [], "resource_types": ["文本", "图片", "视频"], "min_words": 50},
    {"id": "cat_ent", "name": "娱乐", "description": "影视、音乐、综艺、明星与网络流行文化", "keywords": ["电影", "电视剧", "综艺", "明星", "演员", "导演", "歌手", "演唱会", "票房", "收视", "新歌", "MV", "红毯", "娱乐圈"], "exclude_keywords": [], "resource_types": ["文本", "图片", "视频", "字幕"], "min_words": 30},
    {"id": "cat_sports", "name": "体育", "description": "足球、篮球、电竞及各类体育赛事", "keywords": ["足球", "篮球", "NBA", "CBA", "世界杯", "欧冠", "中超", "奥运", "冠军", "决赛", "球员", "教练", "电竞", "比赛"], "exclude_keywords": [], "resource_types": ["文本", "图片", "视频"], "min_words": 30},
    {"id": "cat_edu", "name": "教育", "description": "高校、考试、基础教育与教育政策", "keywords": ["教育部", "高校", "大学", "考研", "高考", "中考", "招生", "学校", "教师", "学生", "留学", "考试", "课程"], "exclude_keywords": [], "resource_types": ["文本", "图片", "PDF", "Word"], "min_words": 50},
    {"id": "cat_health", "name": "健康", "description": "医疗、健康养生、疾病防控与医药", "keywords": ["医院", "医生", "健康", "疾病", "疫苗", "药品", "医保", "养生", "睡眠", "营养", "癌症", "流感", "门诊"], "exclude_keywords": [], "resource_types": ["文本", "图片", "PDF"], "min_words": 50},
    {"id": "cat_intl", "name": "国际", "description": "国际局势、外交、海外事件与全球热点", "keywords": ["美国", "俄罗斯", "乌克兰", "欧洲", "日本", "韩国", "联合国", "白宫", "外交部", "总统", "首相", "国际", "海外"], "exclude_keywords": [], "resource_types": ["文本", "图片", "PDF"], "min_words": 50},
    {"id": "cat_auto", "name": "汽车", "description": "新能源汽车、车企、智能驾驶与出行", "keywords": ["汽车", "新能源车", "电动车", "比亚迪", "特斯拉", "蔚来", "小鹏", "理想", "小米汽车", "智能驾驶", "电池", "车企", "续航"], "exclude_keywords": [], "resource_types": ["文本", "图片", "视频"], "min_words": 40},
    {"id": "cat_game", "name": "游戏", "description": "游戏新作、电竞赛事、游戏公司与玩家社区", "keywords": ["游戏", "Steam", "主机", "PS5", "Switch", "手游", "网游", "原神", "王者荣耀", "英雄联盟", "版本更新", "玩家"], "exclude_keywords": [], "resource_types": ["文本", "图片", "视频"], "min_words": 30},
    {"id": "cat_life", "name": "生活", "description": "消费、美食、旅游、家居与实用生活资讯", "keywords": ["美食", "旅游", "攻略", "穿搭", "家居", "优惠", "消费", "假期", "出行", "天气", "菜谱"], "exclude_keywords": [], "resource_types": ["文本", "图片", "视频"], "min_words": 30},
    {"id": "cat_other", "name": "其他", "description": "以上分类之外的综合内容", "keywords": [], "exclude_keywords": [], "resource_types": ["文本", "图片"], "min_words": 0},
]

DEFAULT_STANDARD = {
    "target_resource_types": ["文本", "图片", "PDF", "Word", "Excel", "字幕", "音频", "视频"],
    "min_words": 60,
    "relevance_threshold": 0.0,
    "auto_translate": True,
    "notes": "自动抓取网页正文与页面内的文档、图片、音视频及字幕附件；每个主题在日期目录下同时建立「原版」和「翻译版」两个文件夹。",
}


def load_categories() -> dict:
    with _LOCK:
        data = read_json(paths.CATEGORIES_FILE, {})
        if not data or not data.get("categories"):
            data = {"categories": copy.deepcopy(DEFAULT_CATEGORIES), "standard": copy.deepcopy(DEFAULT_STANDARD)}
            write_json(paths.CATEGORIES_FILE, data)
        data.setdefault("standard", copy.deepcopy(DEFAULT_STANDARD))
        for c in data["categories"]:
            c.setdefault("keywords", [])
            c.setdefault("exclude_keywords", [])
            c.setdefault("resource_types", [])
            c.setdefault("min_words", 0)
        return data


def save_categories(data: dict) -> dict:
    with _LOCK:
        data = {"categories": data.get("categories", []), "standard": deep_merge(DEFAULT_STANDARD, data.get("standard", {}))}
        for i, c in enumerate(data["categories"]):
            c.setdefault("id", f"cat_{uuid.uuid4().hex[:8]}");
            c.setdefault("description", "")
            c.setdefault("keywords", [])
            c.setdefault("exclude_keywords", [])
            c.setdefault("resource_types", [])
        write_json(paths.CATEGORIES_FILE, data)
        return data


DEFAULT_SITES = [
    {"id": "site_ithome", "name": "IT之家", "url": "https://www.ithome.com/", "mode": "auto", "max_pages": 3, "enabled": True, "translate": True, "attachments": True, "category_hint": "科技", "created_at": "2026-12-28T00:00:00+08:00", "last_run": "", "last_status": ""},
    {"id": "site_sspai", "name": "少数派", "url": "https://sspai.com/", "mode": "auto", "max_pages": 3, "enabled": True, "translate": True, "attachments": True, "category_hint": "科技", "created_at": "2026-12-28T00:00:00+08:00", "last_run": "", "last_status": ""},
    {"id": "site_36kr", "name": "36氪", "url": "https://36kr.com/", "mode": "auto", "max_pages": 3, "enabled": True, "translate": True, "attachments": True, "category_hint": "财经", "created_at": "2026-12-28T00:00:00+08:00", "last_run": "", "last_status": ""},
    {"id": "site_thepaper", "name": "澎湃新闻", "url": "https://www.thepaper.cn/", "mode": "auto", "max_pages": 3, "enabled": True, "translate": True, "attachments": True, "category_hint": "社会", "created_at": "2026-12-28T00:00:00+08:00", "last_run": "", "last_status": ""},
]


def load_sites() -> list:
    with _LOCK:
        data = read_json(paths.SITES_FILE, None)
        if data is None:
            data = copy.deepcopy(DEFAULT_SITES)
            write_json(paths.SITES_FILE, data)
        for s in data:
            if isinstance(s, dict):
                s.setdefault("include_subdomains", True)
        return data


def save_sites(sites: list) -> list:
    with _LOCK:
        write_json(paths.SITES_FILE, sites)
        return sites


DEFAULT_HOT_SOURCES = [
    {"id": "hot_weibo", "name": "微博热搜", "url": "https://weibo.com/ajax/side/hotSearch", "kind": "weibo", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
    {"id": "hot_zhihu", "name": "知乎热榜", "url": "https://api.zhihu.com/topstory/hot-lists/total?limit=50", "kind": "zhihu", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
    {"id": "hot_baidu", "name": "百度热搜", "url": "https://top.baidu.com/board?tab=realtime", "kind": "baidu", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
    {"id": "hot_bilibili", "name": "哔哩哔哩热门", "url": "https://api.bilibili.com/x/web-interface/popular?ps=30&pn=1", "kind": "bilibili", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
    {"id": "hot_toutiao", "name": "今日头条热榜", "url": "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc", "kind": "toutiao", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
    {"id": "hot_ithome", "name": "IT之家 RSS", "url": "https://www.ithome.com/rss/", "kind": "rss", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
    {"id": "hot_36kr", "name": "36氪 RSS", "url": "https://www.36kr.com/feed", "kind": "rss", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
    {"id": "hot_sspai", "name": "少数派 RSS", "url": "https://sspai.com/feed", "kind": "rss", "enabled": True, "max_items": 5, "include_attachments": True, "translate": True, "builtin": True},
]


def load_hot_sources() -> list:
    with _LOCK:
        data = read_json(paths.HOTSOURCES_FILE, None)
        if data is None:
            data = copy.deepcopy(DEFAULT_HOT_SOURCES)
            write_json(paths.HOTSOURCES_FILE, data)
        return data


def save_hot_sources(sources: list) -> list:
    with _LOCK:
        write_json(paths.HOTSOURCES_FILE, sources)
        return sources


DEFAULT_SCHEDULES = [
    {"id": "sch_morning", "name": "每日热点早报", "cron": "0 8 * * *", "target_type": "hot_all", "target_ids": [], "enabled": False, "created_at": "2026-12-28T00:00:00+08:00", "last_run": "", "last_result": ""},
    {"id": "sch_every2h", "name": "每2小时热点追踪", "cron": "0 */2 * * *", "target_type": "hot_all", "target_ids": [], "enabled": False, "created_at": "2026-12-28T00:00:00+08:00", "last_run": "", "last_result": ""},
]


def load_schedules() -> list:
    with _LOCK:
        data = read_json(paths.SCHEDULES_FILE, None)
        if data is None:
            data = copy.deepcopy(DEFAULT_SCHEDULES)
            write_json(paths.SCHEDULES_FILE, data)
        return data


def save_schedules(schedules: list) -> list:
    with _LOCK:
        write_json(paths.SCHEDULES_FILE, schedules)
        return schedules