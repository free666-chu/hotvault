"""Offline translation engine wrapper (Argos Translate + CTranslate2).

This module uses a dedicated machine-translation model (OpenNMT / CTranslate2)
and never calls an LLM or any remote AI API.  All models live under
``engines/argos/packages`` and the engine works without network access.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from . import paths

ARGOS_DIR = paths.ROOT / "engines" / "argos"
PKG_DIR = ARGOS_DIR / "packages"

_LOCK = threading.RLock()
_STATE: dict = {}


class MTError(RuntimeError):
    pass


def _settings():
    import argostranslate.settings as s

    s.data_dir = ARGOS_DIR
    s.package_dirs = [PKG_DIR]
    s.package_data_dir = PKG_DIR
    s.downloads_dir = ARGOS_DIR / "downloads"
    return s


def _ensure() -> dict:
    with _LOCK:
        if _STATE.get("ready"):
            return _STATE
        if not PKG_DIR.is_dir():
            raise MTError("尚未安装离线翻译模型目录 engines/argos/packages")
        try:
            # Avoid argostranslate importing/initialising stanza or minisbd at all:
            # we call CTranslate2 directly with our own sentence splitter.
            _settings()
            import argostranslate.package as apkg
            from argostranslate import translate as atranslate
        except Exception as e:  # noqa: BLE001
            raise MTError(f"Argos Translate 尚未安装或加载失败: {e}") from e

        try:
            atranslate.get_installed_languages.cache_clear()
        except Exception:
            pass
        try:
            packages = [p for p in apkg.get_installed_packages() if getattr(p, "type", "translate") == "translate"]
        except Exception as e:  # noqa: BLE001
            raise MTError(f"读取离线翻译模型失败: {e}") from e
        if not packages:
            raise MTError("engines/argos/packages 里没有已安装的翻译模型")

        pkgs: dict[tuple[str, str], object] = {}
        names: dict[str, str] = {}
        for p in packages:
            pkgs[(p.from_code, p.to_code)] = p
            names[p.from_code] = p.from_name
            names[p.to_code] = p.to_name
        _STATE.update({"ready": True, "pkgs": pkgs, "names": names, "runtimes": {}, "cache": {}, "version": _argos_version()})
        return _STATE


def _argos_version() -> str:
    try:
        import importlib.metadata as md

        return md.version("argostranslate")
    except Exception:
        return "1.11.0"


def _runtime(src: str, dst: str):
    key = (src, dst)
    rt = _STATE["runtimes"].get(key)
    if rt is not None:
        return rt
    pkg = _STATE["pkgs"][key]
    try:
        import ctranslate2
        from argostranslate import settings as s
    except Exception as e:  # noqa: BLE001
        raise MTError(f"缺少 CTranslate2 运行时: {e}") from e
    model_dir = str(Path(pkg.package_path) / "model")
    if not Path(model_dir).is_dir():
        raise MTError(f"翻译模型文件缺失: {model_dir}")
    try:
        translator = ctranslate2.Translator(
            model_dir,
            device="cpu",
            inter_threads=1,
            intra_threads=int(getattr(s, "intra_threads", 0) or 0),
            compute_type=getattr(s, "compute_type", "default"),
        )
    except Exception:
        translator = ctranslate2.Translator(model_dir, device="cpu", inter_threads=1, intra_threads=0)
    rt = {"pkg": pkg, "translator": translator, "tokenizer": pkg.tokenizer}
    _STATE["runtimes"][key] = rt
    return rt


_SENT_SPLIT_RE = re.compile(r"(?<=[。！？；!?])|(?<=\.)(?=\s|$)")


def split_sentences(text: str) -> list[str]:
    """Lightweight language-neutral sentence splitter (keeps punctuation)."""
    text = (text or "").strip()
    if not text:
        return []
    parts = [p.strip() for p in _SENT_SPLIT_RE.split(text) if p and p.strip()]
    out: list[str] = []
    for p in parts:
        if len(p) > 700:
            for i in range(0, len(p), 500):
                out.append(p[i:i + 500])
        else:
            out.append(p)
    return out or [text]


def _decode_tokens(rt, tokens: list[str]) -> str:
    pkg = rt["pkg"]
    try:
        value = rt["tokenizer"].decode(tokens)
    except Exception:
        value = " ".join(tokens)
    prefix = getattr(pkg, "target_prefix", "") or ""
    if prefix and value.startswith(prefix):
        value = value[len(prefix):]
    return value.strip()


def _postprocess_zh(s: str) -> str:
    if not s:
        return s
    s = re.sub(r"\.(?=[\s\u4e00-\u9fff]|$)", "。", s)
    s = re.sub(r"\?(?=[\s\u4e00-\u9fff]|$)", "？", s)
    s = re.sub(r"!(?=[\s\u4e00-\u9fff]|$)", "！", s)
    s = re.sub(r"，\s*", "，", s)
    s = re.sub(r",\s*(?=[\u4e00-\u9fff])", "，", s)
    s = re.sub(r"。\s*", "。", s)
    # Argos 处理带占位符的句子时会在相邻汉字之间留下空格；中文正文不需要
    s = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", s)
    return s.strip()


def _translate_batch_direct(text: str, src: str, dst: str, max_batch: int = 24) -> str:
    rt = _runtime(src, dst)
    if "\n" in text:
        return "\n".join(_translate_batch_direct(line, src, dst, max_batch) if line.strip() else line for line in text.split("\n"))
    sents = split_sentences(text)
    if not sents:
        return ""
    pkg = rt["pkg"]
    tokenizer = rt["tokenizer"]
    translator = rt["translator"]
    prefix = getattr(pkg, "target_prefix", "") or ""
    out_parts: list[str] = []
    for i in range(0, len(sents), max_batch):
        batch = sents[i:i + max_batch]
        tok = [tokenizer.encode(s) for s in batch if s.strip()]
        if not tok:
            continue
        target_prefix = [[prefix]] * len(tok) if prefix else None
        try:
            results = translator.translate_batch(
                tok,
                target_prefix=target_prefix,
                replace_unknowns=True,
                max_batch_size=32,
                batch_type="tokens",
                beam_size=2,
                num_hypotheses=1,
                length_penalty=0.2,
                return_scores=True,
            )
        except Exception as e:  # noqa: BLE001
            raise MTError(f"离线翻译推理失败: {e}") from e
        for res in results:
            if hasattr(res, "hypotheses"):
                hyp = res.hypotheses[0]
            elif isinstance(res, dict):
                hyp = res["hypotheses"][0]
            else:
                hyp = res[0][0]
            out_parts.append(_decode_tokens(rt, hyp))
    result = "".join(out_parts)
    return _postprocess_zh(result) if dst == "zh" else result


# ---------------------------------------------------------------------------
#  language detection / routing
# ---------------------------------------------------------------------------

_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_TRAD_SAMPLE = set("這個們來說時會為與對開關發現實體學國點兒麼樣進還經過動產業務網絡資訊軟體灣區間題應該機會經濟營運銷價錢買賣書寫讀聽講話語臺灣")


def detect_language(text: str) -> str:
    sample = (text or "")[:4000]
    kana = len(_KANA_RE.findall(sample))
    hangul = len(_HANGUL_RE.findall(sample))
    cjk = len(_CJK_RE.findall(sample))
    cyr = len(_CYRILLIC_RE.findall(sample))
    lat = len(_LATIN_RE.findall(sample))
    if kana >= 2 and kana + cjk > 0:
        return "ja"
    if hangul >= 2:
        return "ko"
    if cyr >= max(6, lat * 0.5 + cjk * 0.5):
        return "ru"
    if cjk >= 2 and cjk >= lat * 0.6:
        return "zh"
    # crude Latin-language hints for the common installed pivots
    low = " " + re.sub(r"[^a-zà-ÿ' ]+", " ", sample.lower()) + " "
    scores = {
        "fr": sum(low.count(w) for w in (" le ", " la ", " les ", " des ", " est ", " pour ", " dans ", " une ", " du ")),
        "de": sum(low.count(w) for w in (" der ", " die ", " das ", " und ", " ist ", " nicht ", " mit ", " ein ", " den ")),
        "en": sum(low.count(w) for w in (" the ", " and ", " is ", " of ", " to ", " in ", " that ", " for ", " with ")),
    }
    if scores["fr"] >= 3 and scores["fr"] > scores["en"]:
        return "fr"
    if scores["de"] >= 3 and scores["de"] > scores["en"]:
        return "de"
    return "en"


def is_simplified_chinese(text: str) -> bool:
    sample = (text or "")[:30000]
    letters = sum(1 for ch in sample if ch.isalpha())
    cjk = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    if cjk < 2 or cjk / max(1, letters) < 0.4:
        return False
    trad_hits = sum(1 for ch in sample if ch in _TRAD_SAMPLE)
    return trad_hits == 0


def _opencc_t2s(text: str) -> str:
    try:
        from opencc import OpenCC  # type: ignore

        global _OPENCC
        try:
            _OPENCC
        except NameError:
            _OPENCC = OpenCC("t2s")
        return _OPENCC.convert(text)
    except Exception:
        return ""


def _route(src: str, dst: str = "zh") -> list[tuple[str, str]]:
    pkgs = _STATE["pkgs"]
    if src == dst:
        return []
    if (src, dst) in pkgs:
        return [(src, dst)]
    if (src, "en") in pkgs and ("en", dst) in pkgs:
        return [(src, "en"), ("en", dst)]
    # if src unknown but English -> Chinese exists, still try English
    if ("en", dst) in pkgs and src not in {a for a, _ in pkgs}:
        return [("en", dst)]
    return []


def available_pairs() -> list[str]:
    try:
        st = _ensure()
    except MTError:
        return []
    return sorted(f"{a}->{b}" for (a, b) in st["pkgs"].keys())


def is_available() -> bool:
    try:
        st = _ensure()
        return bool(st.get("pkgs"))
    except Exception:
        return False


def has_route_to_zh(src: str) -> bool:
    try:
        _ensure()
    except Exception:
        return False
    return bool(_route(src, "zh"))


def translation_capabilities() -> list[str]:
    """Human-readable list of source languages that can be translated to Simplified Chinese."""
    try:
        st = _ensure()
    except Exception:
        return []
    pairs = st["pkgs"]
    caps = []
    names = st["names"]
    for code, name in sorted(names.items()):
        if code == "zh":
            continue
        if (code, "zh") in pairs or ((code, "en") in pairs and ("en", "zh") in pairs):
            caps.append(f"{name}({code}) → 简体中文")
    return caps


def translate(text: str, src_lang: str | None = None, dst_lang: str = "zh") -> str:
    """Translate text to Simplified Chinese using local Argos models only."""
    if not text or not text.strip():
        return text
    st = _ensure()
    st_src = (src_lang or "").strip().lower()
    if st_src in ("", "auto", "自动", "自动检测"):
        src = detect_language(text)
    else:
        src = {"zh-cn": "zh", "zh-hans": "zh", "zh-hant": "zh", "中文": "zh", "english": "en"}.get(st_src, st_src)
    if src == "zh":
        if is_simplified_chinese(text):
            return text
        # Traditional Chinese -> Simplified Chinese via OpenCC (character conversion, not MT)
        converted = _opencc_t2s(text)
        if converted:
            return converted
        # fallback: pivot via English if OpenCC is unavailable
        if ("zh", "en") in st["pkgs"] and ("en", "zh") in st["pkgs"]:
            cache_key = ("zh-hant->zh", text)
            cached = st["cache"].get(cache_key)
            if cached is not None:
                return cached
            mid = _translate_batch_direct(text, "zh", "en")
            out = _translate_batch_direct(mid, "en", "zh")
            st["cache"][cache_key] = out
            return out
        return text
    route = _route(src, dst_lang)
    if not route:
        # last resort: if latin text, treat as English
        if _LATIN_RE.search(text) and ("en", dst_lang) in st["pkgs"]:
            route = [("en", dst_lang)]
            src = "en"
        else:
            raise MTError(f"未安装 {src} → 简体中文 的离线翻译模型（可运行 scripts\\install_argos_models.py {src}->en）")
    cache_key = (src, text)
    cached = st["cache"].get(cache_key)
    if cached is not None:
        return cached
    cur = text
    for a, b in route:
        cur = _translate_batch_direct(cur, a, b)
    st["cache"][cache_key] = cur
    return cur


def test_translation() -> tuple[str, str]:
    """Return (source, translated) smoke-test strings."""
    src = "Artificial intelligence is changing the way people work and learn. Open source translators keep documents offline and private."
    return src, translate(src, "en")


def evict_cache() -> None:
    try:
        _STATE.get("cache", {}).clear()
    except Exception:
        pass