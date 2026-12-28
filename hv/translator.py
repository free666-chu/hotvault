from __future__ import annotations

import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

from . import llm, paths, store
from .extractor import IMAGE_EXTS, TRANSLATABLE_EXTS, EXT_KINDS

_LH = {}


class TranslationError(RuntimeError):
    pass


def _lh():
    """Import LinguaHaru's engine modules (its package is also named `core`)."""
    if _LH:
        return _LH
    lh_dir = str(paths.LINGUA_DIR)
    if lh_dir not in sys.path:
        sys.path.insert(0, lh_dir)
    if not paths.LINGUA_DIR.exists():
        raise TranslationError("未找到 LinguaHaru 引擎目录")
    from core import backend as lh_backend  # type: ignore
    from core.api_keys import save_api_key_for_model, load_api_key_for_model  # type: ignore
    _LH["backend"] = lh_backend
    _LH["save_key"] = save_api_key_for_model
    _LH["load_key"] = load_api_key_for_model
    return _LH


def sync_api_key(api_key: str = "", model: str = "") -> bool:
    try:
        lh = _lh()
        settings = store.load_settings()
        key = api_key or settings["llm"].get("api_key", "")
        model = model or settings["translate"].get("model") or "(Deepseek) DeepSeek-V4.1-Flash"
        if not key:
            return False
        lh["save_key"](model, key)
        return bool(lh["load_key"](model))
    except Exception:
        return False


def remember_synced_key() -> str:
    """Reload settings and sync key to LinguaHaru if key present (best effort)."""
    try:
        settings = store.load_settings()
        key = settings["llm"].get("api_key", "")
        if key:
            sync_api_key(key, settings["translate"].get("model", ""))
        return key
    except Exception:
        return ""


def _flags() -> dict:
    return {
        "excel_bilingual_mode": False, "word_bilingual_mode": False, "pdf_bilingual_mode": False,
        "subtitle_bilingual_mode": False, "txt_bilingual_mode": False, "md_bilingual_mode": False,
        "epub_bilingual_mode": False, "html_bilingual_mode": False,
    }


def supported_for_translation(ext: str) -> bool:
    return (ext or "").lower() in TRANSLATABLE_EXTS


_TRAD_ONLY = set("這個們來說時會為與對開關發現實體學國點兒麼樣進還經過動產業務網絡資訊軟體灣區間題應該機會經濟營運銷價錢買賣書寫讀聽講話語臺灣")
_PLAIN_TEXT_EXTS = {".md", ".markdown", ".txt", ".html", ".htm", ".srt", ".vtt", ".ass", ".ssa", ".lrc"}


def is_already_simplified(text: str) -> bool:
    """Heuristic: text is predominantly Simplified Chinese, so translating it again is unnecessary."""
    sample = (text or "")[:30000]
    letters = sum(1 for ch in sample if ch.isalpha())
    if letters < 20:
        return False
    cjk = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    if cjk / letters < 0.45:
        return False
    trad_hits = sum(1 for ch in sample if ch in _TRAD_ONLY)
    return trad_hits < 3


def _copy_file(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.resolve() == src.resolve():
        return dst
    shutil.copy2(src, dst)
    return dst


def translate_file(src: str | Path, dst_dir: str | Path, dst_name: str | None = None, log=None,
                   model: str | None = None, dst_lang: str | None = None) -> dict:
    """Translate one file with LinguaHaru, keeping the original format/naming in dst_dir."""
    src = Path(src)
    dst_dir = Path(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / (dst_name or src.name)
    ext = src.suffix.lower()
    t0 = time.time()

    if not src.exists():
        return {"ok": False, "status": "failed", "src": src.name, "dst": dst.name, "error": "文件不存在", "elapsed": 0}

    if ext not in TRANSLATABLE_EXTS:
        try:
            _copy_file(src, dst)
            kind = EXT_KINDS.get(ext, "文件")
            return {"ok": True, "status": "copied", "src": src.name, "dst": dst.name,
                    "note": f"{kind}无文本可翻译，已原样复制到翻译版", "elapsed": round(time.time() - t0, 2)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "status": "failed", "src": src.name, "dst": dst.name, "error": str(e), "elapsed": round(time.time() - t0, 2)}

    if ext in _PLAIN_TEXT_EXTS:
        try:
            raw = src.read_text(encoding="utf-8", errors="replace")
            if ext in (".html", ".htm"):
                raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
                raw = re.sub(r"(?s)<[^>]+>", " ", raw)
            if is_already_simplified(raw):
                _copy_file(src, dst)
                return {"ok": True, "status": "copied", "src": src.name, "dst": dst.name,
                        "note": "原文已是简体中文，无需翻译，保持原格式", "elapsed": round(time.time() - t0, 2)}
        except Exception:
            pass

    try:
        lh = _lh()
        backend = lh["backend"]
        settings = store.load_settings()
        model = model or settings["translate"].get("model") or "(Deepseek) DeepSeek-V4.1-Flash"
        dst_lang = dst_lang or settings["translate"].get("dst_lang") or "中文"
        api_key = lh["load_key"](model) or settings["llm"].get("api_key", "")
        if not api_key:
            raise TranslationError("未配置大模型 API Key")
        try:
            translator_class = backend.get_translator_class(ext, file_path=str(src), **_flags())
        except Exception as e:  # noqa: BLE001
            translator_class = None
            plugin_error = str(e)
        else:
            plugin_error = ""
        if translator_class is None:
            if ext == ".pdf":
                return _pdf_fallback(src, dst_dir, dst, log=log, note=plugin_error)
            raise TranslationError(plugin_error or f"不支持的翻译格式: {ext}")

        job = uuid.uuid4().hex[:10]
        work = paths.LINGUA_WORK_DIR / job
        temp_dir = work / "temp"
        result_dir = work / "result"
        log_dir = work / "log"
        for d in (temp_dir, result_dir, log_dir, paths.LINGUA_WORK_DIR / "history"):
            d.mkdir(parents=True, exist_ok=True)
        thread_count = 4
        try:
            thread_count = max(1, min(int(backend.thread_count_for_mode(True, model) or 4), 4))
        except Exception:
            pass
        translator = translator_class(
            str(src), model, True, api_key,
            backend.language_code(settings["translate"].get("src_lang", "Auto")),
            backend.language_code(dst_lang),
            False,
            max_token=backend.max_token_for_model(model),
            max_retries=2,
            thread_count=thread_count,
            glossary_path=None,
            temp_dir=str(temp_dir),
            result_dir=str(result_dir),
            session_lang="zh",
            log_dir=str(log_dir),
            history_dir=str(paths.LINGUA_WORK_DIR / "history"),
        )

        def _progress(v, desc=None):
            if log and desc:
                try:
                    log(f"翻译中 [{src.name}] {int(v * 100)}% {desc}")
                except Exception:
                    pass

        out_path, missing = translator.process(str(src.with_suffix("")), ext, progress_callback=_progress)
        if not out_path or not os.path.exists(out_path):
            raise TranslationError("翻译引擎未生成输出文件")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if Path(out_path).resolve() != dst.resolve():
            shutil.copy2(out_path, dst)
        tokens = int(getattr(translator, "total_tokens", 0) or 0)
        note = f"缺少 {len(missing)} 段译文" if missing else ""
        return {"ok": True, "status": "translated", "src": src.name, "dst": dst.name, "note": note,
                "tokens": tokens, "elapsed": round(time.time() - t0, 2)}
    except Exception as e:  # noqa: BLE001
        err = str(e)
        if log:
            try:
                log(f"翻译失败 [{src.name}]: {err[:200]}")
            except Exception:
                pass
        return {"ok": False, "status": "failed", "src": src.name, "dst": dst.name, "error": err[:300], "elapsed": round(time.time() - t0, 2)}


def _pdf_fallback(src: Path, dst_dir: Path, dst: Path, log=None, note: str = "") -> dict:
    """When the optional PDF plugin isn't installed, extract text + LLM translate to txt."""
    t0 = time.time()
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(src))
        texts = []
        for page in reader.pages[:60]:
            try:
                texts.append(page.extract_text() or "")
            except Exception:
                continue
        raw = "\n".join(texts).strip()
        _copy_file(src, dst)
        txt_dst = dst_dir / (src.stem + "_中文译文.txt")
        if raw and llm.is_configured():
            if log:
                log(f"PDF 插件不可用，改用文本提取+大模型翻译: {src.name}")
            translated = translate_long_text(raw, log=log)
            txt_dst.write_text(translated, encoding="utf-8")
            return {"ok": True, "status": "partial", "src": src.name, "dst": dst.name,
                    "note": "PDF 版式保留插件未安装，已输出中文纯文本译文（_中文译文.txt）", "elapsed": round(time.time() - t0, 2)}
        return {"ok": True, "status": "copied", "src": src.name, "dst": dst.name,
                "note": "PDF 未提取到可翻译文本，已原样复制", "elapsed": round(time.time() - t0, 2)}
    except Exception as e:  # noqa: BLE001
        try:
            _copy_file(src, dst)
        except Exception:
            pass
        return {"ok": False, "status": "failed", "src": src.name, "dst": dst.name,
                "error": f"PDF 翻译失败: {e}", "elapsed": round(time.time() - t0, 2)}


def translate_long_text(text: str, log=None, chunk_size: int = 3200) -> str:
    """Plain-text translation fallback using the configured LLM (keeps Markdown layout)."""
    text = (text or "").strip()
    if not text:
        return ""
    if not llm.is_configured():
        raise TranslationError("未配置大模型 API Key")
    paragraphs = text.split("\n")
    chunks, buf = [], ""
    for p in paragraphs:
        if len(buf) + len(p) + 1 > chunk_size and buf:
            chunks.append(buf)
            buf = p
        else:
            buf = (buf + "\n" + p) if buf else p
    if buf:
        chunks.append(buf)
    out = []
    system = ("你是专业翻译。把用户提供的文本完整翻译成简体中文。严格保持原有的 Markdown 标题、列表、链接、"
              "代码块、表格和段落结构，不添加解释，不总结，只输出译文。")
    for i, chunk in enumerate(chunks):
        if log:
            try:
                log(f"大模型翻译文本片段 {i + 1}/{len(chunks)}")
            except Exception:
                pass
        translated = llm.chat([{"role": "system", "content": system}, {"role": "user", "content": chunk}],
                              temperature=0.2, max_tokens=4096, timeout=180)
        out.append(translated)
    return "\n".join(out)


def target_language_code() -> str:
    return "zh"


def test_engine() -> dict:
    """Run a tiny end-to-end translation through LinguaHaru."""
    import tempfile
    t0 = time.time()
    try:
        lh = _lh()
        backend = lh["backend"]
        settings = store.load_settings()
        model = settings["translate"].get("model") or "(Deepseek) DeepSeek-V4.1-Flash"
        key = remember_synced_key() or lh["load_key"](model)
        if not key:
            return {"ok": False, "error": "尚未配置大模型 API Key"}
        tmp = paths.WORK_DIR / "engine_test"
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        f = tmp / "hello.txt"
        f.write_text("HotVault translation engine is ready. It keeps the original format.", encoding="utf-8")
        res = translate_file(f, tmp / "out", log=None, model=model)
        return {"ok": bool(res.get("ok")), "reply": res.get("dst") or res.get("error"), "elapsed": round(time.time() - t0, 2),
                "status": res.get("status"), "version": _lh_version(), "models": backend.scan_online_models()}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}


def _lh_version() -> str:
    try:
        import json
        v = json.loads((paths.LINGUA_DIR / "version.json").read_text(encoding="utf-8"))
        return str(v.get("version", "7.4.2"))
    except Exception:
        return "7.4.2"