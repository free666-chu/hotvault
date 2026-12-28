"""本地音色学习模块：从上传的人声音频提取参考音色，自动转写参考文本，
登记到 pyVideoTrans 的 ZipVoice 音色列表，供视频翻译配音时直接选用。

模型：ZipVoice 中英零样本音色克隆（sherpa-onnx ONNX int8，CPU 可跑，无需训练）。
数据目录：data/voice_profiles/<id>/{reference.wav, meta.json, preview.wav}
引擎引用目录：engines/pyvideotrans/f5-tts/<id>.wav
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from hv import downloader, paths, store

ENGINE_DIR = paths.ENGINES_DIR / "pyvideotrans"
ENGINE_PY = ENGINE_DIR / ".venv" / "Scripts" / "python.exe"
ENGINE_CLI = ENGINE_DIR / "cli.py"
ENGINE_MODELS = ENGINE_DIR / "models"
ZIPVOICE_DIR = ENGINE_MODELS / "zipvoice"
ENGINE_F5_DIR = ENGINE_DIR / "f5-tts"
PARAMS_FILE = ENGINE_DIR / "videotrans" / "params.json"
ASR_DIR = ENGINE_MODELS / "models--Systran--faster-whisper-tiny"

PROFILES_DIR = paths.DATA_DIR / "voice_profiles"
UPLOAD_TMP_DIR = PROFILES_DIR / "_uploads"
TRASH_DIR = PROFILES_DIR / "_trash"
PREVIEW_TMP_DIR = PROFILES_DIR / "_preview_tmp"

ALLOWED_AUDIO_EXTS = {
    ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma",
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".m4v",
}
SUPPORTED_TARGET_PREFIXES = {"zh", "en"}
MAX_SAMPLE_SECONDS = 10
_SYNC_LOCK = threading.RLock()


def _creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def engine_status() -> dict[str, Any]:
    needed = ["decoder.int8.onnx", "encoder.int8.onnx", "tokens.txt", "lexicon.txt", "vocos_24khz.onnx"]
    missing = [n for n in needed if not (ZIPVOICE_DIR / n).is_file() or (ZIPVOICE_DIR / n).stat().st_size <= 0]
    size_mb = 0.0
    if ZIPVOICE_DIR.exists():
        try:
            size_mb = round(sum(p.stat().st_size for p in ZIPVOICE_DIR.rglob("*") if p.is_file()) / 1024 / 1024, 1)
        except Exception:
            size_mb = 0.0
    asr_ok = ASR_DIR.exists() and (ASR_DIR / "model.bin").exists()
    ready = bool((ENGINE_PY.exists() and ENGINE_CLI.exists() and not missing))
    return {
        "name": "ZipVoice 音色克隆（ONNX int8 · 本地 CPU）",
        "engine": "zipvoice",
        "ready": ready,
        "model_dir": str(ZIPVOICE_DIR),
        "size_mb": size_mb,
        "missing": missing,
        "asr_ready": asr_ok,
        "supported_targets": sorted(SUPPORTED_TARGET_PREFIXES),
        "uses_training": False,
        "note": "零样本音色克隆：不需要训练，取 3–10 秒清晰人声作为参考音色，自动转写参考文字后即可用于视频翻译配音。",
    }


def _ensure_dirs() -> None:
    for d in (PROFILES_DIR, UPLOAD_TMP_DIR, TRASH_DIR, PREVIEW_TMP_DIR, ENGINE_F5_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _valid_id(pid: str) -> bool:
    return bool(re.fullmatch(r"hv_voice_[0-9a-f]{8}", str(pid or "")))


def _profile_dir(pid: str) -> Path:
    if not _valid_id(pid):
        raise ValueError("无效的音色编号")
    return PROFILES_DIR / pid


def new_upload_path(filename: str) -> tuple[str, str, Path]:
    _ensure_dirs()
    token = uuid.uuid4().hex[:10]
    raw = Path(str(filename or "audio.wav")).name.strip()
    raw = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip(" .") or "audio.wav"
    ext = Path(raw).suffix.lower()
    stem = Path(raw).stem[:80].rstrip(" .") or "audio"
    safe = stem + ext
    folder = UPLOAD_TMP_DIR / token
    folder.mkdir(parents=True, exist_ok=True)
    return token, safe, folder / safe


def _duration(path: Path) -> float:
    ffprobe = downloader._media_tool("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=25, creationflags=_creationflags(),
        )
        return float((r.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def _ffmpeg_extract_audio(src: Path, dst: Path, start_sec: float = 0.0) -> None:
    ffmpeg = downloader._media_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg，无法处理音频")
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if start_sec and start_sec > 0:
        cmd += ["-ss", f"{float(start_sec):.3f}"]
    cmd += [
        "-i", str(src),
        "-vn", "-ac", "1", "-ar", "24000", "-t", str(MAX_SAMPLE_SECONDS), str(dst),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=90, creationflags=_creationflags())
    if r.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
        msg = (r.stderr or r.stdout or "").strip().splitlines()
        raise ValueError("无法提取音频：" + (msg[-1] if msg else "转换失败"))


def _transcribe(wav: Path, language: str = "auto") -> tuple[str, str]:
    """用 pyVideoTrans 环境里的本地 faster-whisper tiny 转写参考音频文字。"""
    if not ENGINE_PY.exists():
        return "", ""
    if not ASR_DIR.exists():
        return "", ""
    code = r"""
import sys, json
from faster_whisper import WhisperModel
model_path, wav_path, lang = sys.argv[1], sys.argv[2], sys.argv[3]
m = WhisperModel(model_path, device='cpu', compute_type='int8')
kw = {}
if lang and lang != 'auto':
    kw['language'] = lang
segs, info = m.transcribe(wav_path, vad_filter=False, beam_size=5, **kw)
text = ' '.join(s.text.strip() for s in segs if s.text and s.text.strip()).strip()
print(json.dumps({'text': text, 'language': getattr(info, 'language', '') or ''}, ensure_ascii=False))
"""
    try:
        r = subprocess.run(
            [str(ENGINE_PY), "-c", code, str(ASR_DIR), str(wav), str(language or "auto")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180, creationflags=_creationflags(),
        )
        lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
        for ln in reversed(lines):
            try:
                obj = json.loads(ln)
                return str(obj.get("text") or "").strip(), str(obj.get("language") or "").strip()
            except Exception:
                continue
    except Exception:
        pass
    return "", ""


def _sanitize_ref_text(text: str) -> str:
    t = re.sub(r"[\r\n#]+", " ", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:400]


def _wav_name(pid: str) -> str:
    return f"{pid}.wav"


def _read_meta(pid: str) -> dict[str, Any] | None:
    try:
        pdir = _profile_dir(pid)
    except ValueError:
        return None
    meta = store.read_json(pdir / "meta.json", None)
    if not isinstance(meta, dict) or not meta.get("id"):
        return None
    return meta


def profile_exists(pid: str) -> bool:
    meta = _read_meta(pid)
    if not meta:
        return False
    return (PROFILES_DIR / pid / "reference.wav").is_file() and (ENGINE_F5_DIR / meta.get("wav_name", "")).is_file()


def wav_name_for(pid: str) -> str:
    meta = _read_meta(pid)
    if not meta:
        raise ValueError("音色不存在")
    return str(meta.get("wav_name") or _wav_name(pid))


def _public_profile(meta: dict[str, Any]) -> dict[str, Any]:
    pid = str(meta.get("id") or "")
    prev = PROFILES_DIR / pid / "preview.wav"
    return {
        "id": pid,
        "name": meta.get("name", ""),
        "created_at": meta.get("created_at", ""),
        "ref_text": meta.get("ref_text", ""),
        "language": meta.get("language", ""),
        "duration_sec": meta.get("duration_sec", 0),
        "source_filename": meta.get("source_filename", ""),
        "wav_name": meta.get("wav_name", _wav_name(pid)),
        "engine": "zipvoice",
        "preview_url": f"/voice-media/{pid}/preview.wav" if prev.is_file() else "",
        "preview_mtime": int(prev.stat().st_mtime) if prev.is_file() else 0,
        "preview_at": meta.get("preview_at", ""),
    }


def list_profiles() -> list[dict[str, Any]]:
    _ensure_dirs()
    out: list[dict[str, Any]] = []
    for d in sorted(PROFILES_DIR.iterdir(), key=lambda p: p.name):
        if not d.is_dir() or not _valid_id(d.name):
            continue
        meta = _read_meta(d.name)
        if meta:
            out.append(_public_profile(meta))
    out.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return out


def sync_engine_roles() -> dict[str, Any]:
    """把已学习音色写入 pyVideoTrans 的 f5-tts 目录和 params.json 的 f5tts_role，
    保留 pyVideoTrans 自带的示例角色。"""
    _ensure_dirs()
    with _SYNC_LOCK:
        profiles = list_profiles()
        # 确保引擎 f5-tts 目录中的 wav 与 profile 同步
        for p in profiles:
            pid = p["id"]
            src = PROFILES_DIR / pid / "reference.wav"
            dst = ENGINE_F5_DIR / p["wav_name"]
            if src.is_file():
                try:
                    if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
                        shutil.copy2(src, dst)
                except Exception:
                    pass
        raw: dict[str, Any] = {}
        if PARAMS_FILE.is_file():
            try:
                raw = json.loads(PARAMS_FILE.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raw = {}
            except Exception:
                raw = {}
        existing = str(raw.get("f5tts_role") or "")
        keep: list[str] = []
        for ln in existing.splitlines():
            s = ln.strip()
            if not s or "#" not in s:
                continue
            fname = s.split("#", 1)[0].strip()
            if _valid_id(Path(fname).stem):
                continue
            keep.append(s)
        for p in profiles:
            txt = _sanitize_ref_text(p.get("ref_text") or "")
            if not txt:
                continue
            keep.append(f"{p['wav_name']}#{txt}")
        raw["f5tts_role"] = "\n".join(keep)
        try:
            store.write_json(PARAMS_FILE, raw)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"写入 pyVideoTrans 音色配置失败: {e}") from e
    return {"ok": True, "profiles": len(profiles)}


def learn_from_file(src: Path | str, name: str = "", sample_text: str = "", language: str = "auto", start_sec: float = 0.0) -> dict[str, Any]:
    """学习一段音频/视频里的人声，生成可复用的音色档案。只提取 10 秒以内参考音频。"""
    src = Path(src)
    if not src.is_file():
        raise ValueError("上传的音频文件不存在")
    if src.suffix.lower() not in ALLOWED_AUDIO_EXTS:
        raise ValueError(f"不支持的文件类型：{src.suffix or '无扩展名'}（支持 WAV/MP3/M4A/FLAC/OGG 及常见视频）")
    st = engine_status()
    if not st["ready"]:
        raise RuntimeError("ZipVoice 音色克隆模型未就绪，缺少：" + "、".join(st.get("missing") or ["运行环境"]))

    _ensure_dirs()
    pid = "hv_voice_" + uuid.uuid4().hex[:8]
    pdir = PROFILES_DIR / pid
    pdir.mkdir(parents=True, exist_ok=True)
    ref_wav = pdir / "reference.wav"
    try:
        _ffmpeg_extract_audio(src, ref_wav, start_sec=start_sec)
        info = downloader.probe_video_audio(ref_wav)
        if not info.get("unknown") and (not info.get("has_audio") or not info.get("audible")):
            raise ValueError("音频没有声音或完全静音，无法学习音色")
        dur = _duration(ref_wav)
        if dur < 1.2:
            raise ValueError("音频太短（不足 1.2 秒），请上传 3–10 秒清晰人声")
        text = _sanitize_ref_text(sample_text)
        detected_lang = ""
        if not text:
            text, detected_lang = _transcribe(ref_wav, language)
            text = _sanitize_ref_text(text)
        if not text:
            raise ValueError("没有识别到清晰人声，请上传 3–10 秒有人说话的音频，或手动填写参考文字")
        lang_used = language if str(language or "auto") != "auto" else (detected_lang or "auto")
        safe_name = re.sub(r"\s+", " ", str(name or "").strip()) or src.stem
        safe_name = safe_name[:40]
        wav_name = _wav_name(pid)
        meta = {
            "id": pid,
            "name": safe_name,
            "created_at": store.iso(),
            "ref_text": text,
            "language": lang_used,
            "duration_sec": round(dur, 2),
            "source_filename": src.name,
            "wav_name": wav_name,
            "engine": "zipvoice",
            "start_sec": round(max(0.0, float(start_sec or 0)), 2),
        }
        store.write_json(pdir / "meta.json", meta)
        shutil.copy2(ref_wav, ENGINE_F5_DIR / wav_name)
        sync_engine_roles()
        return _public_profile(meta)
    except Exception:
        # 学习失败时清理未完成的档案目录（不触碰用户原始上传文件）
        try:
            if pdir.exists():
                shutil.rmtree(pdir, ignore_errors=True)
        except Exception:
            pass
        try:
            eng_wav = ENGINE_F5_DIR / _wav_name(pid)
            if eng_wav.exists():
                eng_wav.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def delete_profile(pid: str) -> bool:
    meta = _read_meta(pid)
    if not meta:
        return False
    with _SYNC_LOCK:
        pdir = _profile_dir(pid)
        dest = TRASH_DIR / f"{pid}_{int(time.time())}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if pdir.exists():
                shutil.move(str(pdir), str(dest))
        except Exception:
            pass
        try:
            w = ENGINE_F5_DIR / str(meta.get("wav_name") or _wav_name(pid))
            if w.exists():
                w.unlink(missing_ok=True)
        except Exception:
            pass
        sync_engine_roles()
    return True


def generate_preview(pid: str) -> dict[str, Any]:
    """用已学习音色合成一段试听音频（ZipVoice 本地推理，CPU 上首次约需 1 分钟）。"""
    meta = _read_meta(pid)
    if not meta:
        raise ValueError("音色不存在")
    st = engine_status()
    if not st["ready"]:
        raise RuntimeError("ZipVoice 模型未就绪，无法生成试听")
    pdir = _profile_dir(pid)
    if not (pdir / "reference.wav").is_file():
        raise ValueError("音色参考音频不存在")
    sync_engine_roles()
    tmp = PREVIEW_TMP_DIR / f"{pid}_{int(time.time())}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        lang_is_en = str(meta.get("language") or "").lower().startswith("en")
        test_text = "Hello, this is the preview of the learned voice." if lang_is_en else "你好，这是学习到的音色试听，声音已经完成克隆。"
        target = "en" if lang_is_en else "zh-cn"
        srt = tmp / "preview.srt"
        srt.write_text(f"1\n00:00:00,000 --> 00:00:05,000\n{test_text}\n", encoding="utf-8")
        out_dir = tmp / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        cmd = [
            str(ENGINE_PY), str(ENGINE_CLI),
            "--task", "tts",
            "--name", str(srt),
            "--output-dir", str(out_dir),
            "--tts_type", "10",
            "--voice_role", str(meta.get("wav_name") or _wav_name(pid)),
            "--target_language_code", target,
            "--source_language_code", target,
            "--translate_type", "0",
            "--log-level", "ERROR",
        ]
        r = subprocess.run(
            cmd, cwd=str(ENGINE_DIR), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300, env=env, creationflags=_creationflags(),
        )
        wavs = sorted(out_dir.rglob("*.wav"), key=lambda p: p.stat().st_size, reverse=True) if out_dir.exists() else []
        if r.returncode != 0 or not wavs:
            tail = "\n".join(((r.stdout or "") + "\n" + (r.stderr or "")).strip().splitlines()[-6:])
            raise RuntimeError("试听生成失败：" + (tail[-400:] if tail else f"退出码 {r.returncode}"))
        dst = pdir / "preview.wav"
        shutil.copy2(wavs[0], dst)
        meta["preview_at"] = store.iso()
        store.write_json(pdir / "meta.json", meta)
        return {"ok": True, "url": f"/voice-media/{pid}/preview.wav?t={int(dst.stat().st_mtime)}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)