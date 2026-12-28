from __future__ import annotations

import re
import uuid

from . import llm, store

ALL_RESOURCE_TYPES = ["文本", "图片", "PDF", "Word", "Excel", "PPT", "字幕", "音频", "视频"]


def keyword_classify(title: str, text: str, categories: list, hint: str = "") -> dict:
    hay_title = (title or "").lower()
    hay = ((title or "") + "\n" + (text or "")[:5000]).lower()
    best, best_score, best_hits = None, 0.0, []
    for c in categories:
        if c.get("name") == "其他":
            continue
        kws = [str(k).lower() for k in c.get("keywords", []) if str(k).strip()]
        exc = [str(k).lower() for k in c.get("exclude_keywords", []) if str(k).strip()]
        if any(k in hay for k in exc):
            continue
        hits = [k for k in kws if k in hay]
        score = sum(3.0 if k in hay_title else 1.0 for k in hits)
        if hint and c.get("name") == hint:
            score += 2.5
        if c.get("name") == "其他":
            continue
        if score > best_score:
            best, best_score, best_hits = c, score, hits
    if not best or best_score <= 0:
        other = next((c for c in categories if c.get("name") == "其他"), None) or (categories[-1] if categories else {"name": "其他"})
        best, best_hits = other, []
    score = min(1.0, max(0.3, best_score / 6.0)) if best.get("name") != "其他" else 0.3
    plain = re.sub(r"\s+", " ", (text or "")).strip()
    summary = plain[:140] + ("…" if len(plain) > 140 else "")
    return {
        "category": best.get("name", "其他"),
        "tags": [k for k in best_hits if k][:5],
        "summary": summary,
        "score": round(score, 2),
        "reason": "关键词匹配（未调用大模型）",
        "by": "keyword",
    }


def classify(title: str, text: str, url: str = "", source_name: str = "", hint: str = "") -> dict:
    """Always classify locally with keyword rules (never calls an LLM during crawl)."""
    data = store.load_categories()
    categories = data.get("categories", [])
    return keyword_classify(title, text, categories, hint)


def _norm_list(v) -> list:
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[,，、;；\n]", v) if x.strip()]
    return []


def generate_criteria(description: str) -> dict:
    """Ask the LLM to design a category + crawl-standard set from natural language."""
    if not llm.is_configured():
        raise llm.LLMError("尚未配置大模型 API Key，请先到「系统设置」填写。")
    system = (
        "你是资深数据采集架构师。用户会用自然语言描述他关心的领域和采集偏好，"
        "你要产出一套可直接用于「热点采集归档系统」的分类标准（JSON）。"
        "只输出 JSON 对象，不要输出解释或 Markdown。"
    )
    user = (
        f"用户需求：{description}\n\n"
        "请输出 JSON：\n"
        "{\n"
        " \"categories\": [{\"name\":\"分类名(2-6字)\",\"description\":\"该类内容范围\",\"keywords\":[\"10-20个中英文关键词\"],"
        "\"exclude_keywords\":[\"排除词\"],\"resource_types\":[\"文本\",\"图片\",\"PDF\",\"Word\",\"Excel\",\"字幕\",\"音频\",\"视频\"中选],\"min_words\":60}],\n"
        " \"standard\": {\"target_resource_types\":[\"需要采集的资源类型\"],\"min_words\":60,\"relevance_threshold\":0.3,"
        "\"auto_translate\":true,\"notes\":\"抓取与筛选标准说明\"}\n"
        "}\n"
        f"要求：分类 4-8 个，必须包含一个兜底的「其他」；resource_types 只能从 {ALL_RESOURCE_TYPES} 中选；"
        "关键词要覆盖该领域常见实体与术语，便于后续匹配和自动分类。"
    )
    out = llm.chat_json(system, user, temperature=0.4, max_tokens=6000)
    cats_in = out.get("categories") if isinstance(out, dict) else None
    if not isinstance(cats_in, list) or not cats_in:
        raise llm.LLMError("大模型未返回有效的分类列表")
    cats = []
    seen = set()
    for c in cats_in:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name", "")).strip()[:12]
        if not name or name in seen:
            continue
        seen.add(name)
        rts = [r for r in _norm_list(c.get("resource_types")) if r in ALL_RESOURCE_TYPES] or ["文本", "图片"]
        try:
            mw = int(c.get("min_words", 50) or 0)
        except Exception:
            mw = 50
        cats.append({
            "id": "cat_" + uuid.uuid4().hex[:8],
            "name": name,
            "description": str(c.get("description", "")).strip()[:200],
            "keywords": _norm_list(c.get("keywords"))[:24],
            "exclude_keywords": _norm_list(c.get("exclude_keywords"))[:12],
            "resource_types": rts,
            "min_words": max(0, mw),
        })
    if not any(c["name"] == "其他" for c in cats):
        cats.append({"id": "cat_" + uuid.uuid4().hex[:8], "name": "其他", "description": "以上分类之外的综合内容",
                     "keywords": [], "exclude_keywords": [], "resource_types": ["文本", "图片"], "min_words": 0})
    std_in = out.get("standard") if isinstance(out, dict) and isinstance(out.get("standard"), dict) else {}
    std = store.DEFAULT_STANDARD.copy()
    trt = [r for r in _norm_list(std_in.get("target_resource_types")) if r in ALL_RESOURCE_TYPES]
    if trt:
        std["target_resource_types"] = trt
    try:
        std["min_words"] = max(0, int(std_in.get("min_words", std["min_words"])))
    except Exception:
        pass
    try:
        std["relevance_threshold"] = max(0.0, min(1.0, float(std_in.get("relevance_threshold", 0.0))))
    except Exception:
        pass
    std["auto_translate"] = bool(std_in.get("auto_translate", True))
    if std_in.get("notes"):
        std["notes"] = str(std_in.get("notes"))[:500]
    return {"categories": cats, "standard": std, "raw_description": description}