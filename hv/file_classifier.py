from __future__ import annotations

from collections import Counter
from pathlib import Path

from hv import paths, pipeline, store

# 文件类型分类定义（按展示顺序排列）
TYPE_DEFS = [
    {"key": "word", "name": "Word 文档", "desc": "Word / RTF / ODT 文档", "exts": [".doc", ".docx", ".rtf", ".odt"]},
    {"key": "pdf", "name": "PDF 文档", "desc": "PDF 报告、手册、论文", "exts": [".pdf"]},
    {"key": "image", "name": "图片", "desc": "配图、封面、截图、图标", "exts": [".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".svg", ".avif", ".ico", ".tif", ".tiff", ".heic"]},
    {"key": "video", "name": "视频", "desc": "视频文件与视频附件", "exts": [".mp4", ".webm", ".mov", ".mkv", ".avi", ".flv", ".m4v", ".ts", ".m3u8", ".wmv"]},
    {"key": "audio", "name": "音频", "desc": "音频、播客、语音附件", "exts": [".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".wma", ".opus"]},
    {"key": "subtitle", "name": "字幕", "desc": "SRT / VTT / ASS 等字幕", "exts": [".srt", ".vtt", ".ass", ".ssa", ".lrc"]},
    {"key": "web", "name": "网页", "desc": "网页正文与 HTML 快照", "exts": [".html", ".htm", ".xhtml", ".mhtml", ".mht"]},
    {"key": "text", "name": "文本 / 文章", "desc": "Markdown、纯文本、EPUB", "exts": [".txt", ".md", ".markdown", ".epub"]},
    {"key": "excel", "name": "Excel 表格", "desc": "Excel / CSV / TSV 表格", "exts": [".xls", ".xlsx", ".csv", ".tsv"]},
    {"key": "ppt", "name": "PPT 演示文稿", "desc": "PPT / PPTX 演示文档", "exts": [".ppt", ".pptx"]},
    {"key": "data", "name": "数据 / 清单", "desc": "JSON、XML、YAML 等数据", "exts": [".json", ".xml", ".yaml", ".yml"]},
    {"key": "archive", "name": "压缩包", "desc": "ZIP / RAR / 7Z 等压缩文件", "exts": [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"]},
    {"key": "other", "name": "其他文件", "desc": "未归入以上类型的文件", "exts": []},
]

_BY_KEY = {d["key"]: d for d in TYPE_DEFS}
_EXT_TO_KEY = {ext: d["key"] for d in TYPE_DEFS for ext in d["exts"]}


def _sniff_kind(f: Path) -> str:
    """根据文件名特征与文件头字节，为异常扩展名的文件兜底归类。"""
    low = f.name.lower()
    # 百度等站点图片 URL 常被保存成带查询串的怪文件名，文件名里通常仍能看到原图片后缀
    for token, key in (
        (".jpg", "image"), (".jpeg", "image"), (".png", "image"), (".webp", "image"),
        (".gif", "image"), (".svg", "image"), (".avif", "image"),
        (".docx", "word"), (".doc", "word"), (".pdf", "pdf"),
        (".xlsx", "excel"), (".pptx", "ppt"), (".mp4", "video"), (".webm", "video"),
    ):
        if token in low:
            return key
    try:
        with open(f, "rb") as fh:
            head = fh.read(512)
    except Exception:
        return "other"
    if not head:
        return "other"
    h = head[:64]
    if h.startswith(b"\xff\xd8\xff") or h.startswith(b"\x89PNG\r\n\x1a\n") or h[:6] in (b"GIF87a", b"GIF89a"):
        return "image"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "image"
    if h.startswith(b"BM") or h[:4] in (b"II*\x00", b"MM\x00*"):
        return "image"
    if h[:1] == b"<" and b"<svg" in head.lower():
        return "image"
    if h.startswith(b"%PDF-"):
        return "pdf"
    if h.startswith(b"PK\x03\x04"):
        return "archive"
    if h.startswith(b"ID3") or h[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio"
    if len(h) >= 12 and h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand[:3] in (b"hei", b"mif", b"avi", b"msv"):
            return "image"
        return "video"
    if h[:4] == b"\x1a\x45\xdf\xa3":
        return "video"
    try:
        text = head.decode("utf-8", errors="ignore").lstrip().lower()
        if text.startswith(("<!doctype html", "<html", "<?xml")):
            return "web" if text.startswith(("<!doctype html", "<html")) else "data"
    except Exception:
        pass
    return "other"


def classify_file(f: Path) -> str:
    ext = f.suffix.lower()
    if ext in _EXT_TO_KEY:
        return _EXT_TO_KEY[ext]
    # 无扩展名 / 异常扩展名（例如 .com&app=...、.jpg@1200w）走特征兜底
    if f.name.startswith("."):
        return "other"
    return _sniff_kind(f)


def scan(type_key: str = "", variant: str = "", date: str = "", q: str = "", limit: int = 300, offset: int = 0) -> dict:
    """扫描 output/ 下所有主题的 原版 + 翻译版 内容文件，按文件类型汇总并返回筛选结果。"""
    type_key = str(type_key or "").strip().lower()
    if type_key not in _BY_KEY:
        type_key = ""
    variant = str(variant or "").strip().lower()
    if variant in ("原版", "original"):
        variant = "original"
    elif variant in ("翻译版", "translated"):
        variant = "translated"
    elif variant not in ("original", "translated"):
        variant = ""
    date = str(date or "").strip()
    ql = str(q or "").strip().lower()
    try:
        limit = max(1, min(1000, int(limit)))
    except Exception:
        limit = 300
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0

    stats = {d["key"]: {"count": 0, "bytes": 0, "original": 0, "translated": 0} for d in TYPE_DEFS}
    ext_counter: Counter[str] = Counter()
    date_counter: Counter[str] = Counter()
    topics_with_files: set[tuple[str, str]] = set()
    all_files: list[dict] = []
    total_files = 0
    total_bytes = 0
    total_original = 0
    total_translated = 0

    if paths.OUTPUT_DIR.exists():
        date_dirs = sorted([p for p in paths.OUTPUT_DIR.iterdir() if p.is_dir()], key=lambda p: p.name, reverse=True)
        for d in date_dirs:
            topic_dirs = sorted([p for p in d.iterdir() if p.is_dir()], key=lambda p: p.name)
            for t in topic_dirs:
                meta = store.read_json(t / "meta.json", {})
                topic_title = str(meta.get("title") or t.name)
                topic_cat = str(meta.get("category") or "其他")
                topic_files = 0
                for sub, vkey, vname in (("原版", "original", "原版"), ("翻译版", "translated", "翻译版")):
                    root = t / sub
                    if not root.exists() or not root.is_dir():
                        continue
                    for f in sorted(pipeline._iter_visible_files(root), key=lambda x: x.name.lower()):
                        try:
                            size = f.stat().st_size
                        except OSError:
                            continue
                        key = classify_file(f)
                        ext = f.suffix.lower()
                        ext_counter[ext or "(无扩展名)"] += 1
                        st = stats[key]
                        st["count"] += 1
                        st["bytes"] += size
                        st[vkey] += 1
                        total_files += 1
                        total_bytes += size
                        topic_files += 1
                        if vkey == "original":
                            total_original += 1
                        else:
                            total_translated += 1
                        rel = f.relative_to(paths.OUTPUT_DIR).as_posix()
                        try:
                            subdir = f.parent.relative_to(root).as_posix()
                        except Exception:
                            subdir = ""
                        if subdir == ".":
                            subdir = ""
                        item = {
                            "path": rel,
                            "name": f.name,
                            "ext": ext,
                            "type_key": key,
                            "type_name": _BY_KEY[key]["name"],
                            "size": size,
                            "date": d.name,
                            "topic": t.name,
                            "topic_title": topic_title,
                            "topic_category": topic_cat,
                            "variant": vkey,
                            "variant_name": vname,
                            "sub": subdir,
                        }
                        all_files.append(item)
                if topic_files:
                    topics_with_files.add((d.name, t.name))
                    date_counter[d.name] += topic_files

    # 筛选（分类卡片始终显示全量统计，便于切换）
    filtered = all_files
    if type_key:
        filtered = [x for x in filtered if x["type_key"] == type_key]
    if variant:
        filtered = [x for x in filtered if x["variant"] == variant]
    if date:
        filtered = [x for x in filtered if x["date"] == date]
    if ql:
        def _match(x: dict) -> bool:
            hay = " ".join([
                x["name"], x["path"], x["topic"], x["topic_title"], x["date"],
                x["type_name"], x["variant_name"], x["topic_category"], x["ext"],
            ]).lower()
            return ql in hay
        filtered = [x for x in filtered if _match(x)]

    total_filtered = len(filtered)
    page_files = filtered[offset: offset + limit]

    categories = []
    for d in TYPE_DEFS:
        st = stats[d["key"]]
        exts = Counter(f["ext"] for f in all_files if f["type_key"] == d["key"] and f["ext"])
        categories.append({
            "key": d["key"],
            "name": d["name"],
            "desc": d["desc"],
            "exts": d["exts"],
            "count": st["count"],
            "bytes": st["bytes"],
            "original": st["original"],
            "translated": st["translated"],
            "top_exts": [k for k, _ in exts.most_common(6)],
        })

    return {
        "ok": True,
        "generated_at": store.iso(),
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_original": total_original,
        "total_translated": total_translated,
        "total_topics": len(topics_with_files),
        "categories": categories,
        "dates": [{"date": k, "count": v} for k, v in sorted(date_counter.items(), reverse=True)],
        "filtered_count": total_filtered,
        "files": page_files,
        "limit": limit,
        "offset": offset,
        "scope": {"type": type_key, "variant": variant, "date": date, "q": str(q or "").strip()},
    }