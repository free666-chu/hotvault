from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from hv import downloader, paths, store, voice_learn

ENGINE_DIR = paths.ENGINES_DIR / "pyvideotrans"
ENGINE_PY = ENGINE_DIR / ".venv" / "Scripts" / "python.exe"
CLI_FILE = ENGINE_DIR / "cli.py"
VT_DATA_DIR = paths.DATA_DIR / "video_translate"
UPLOAD_DIR = VT_DATA_DIR / "uploads"
OUTPUT_DIR = VT_DATA_DIR / "outputs"
TRASH_DIR = VT_DATA_DIR / "trash"
EDIT_TMP_DIR = VT_DATA_DIR / "edit_tmp"
JOBS_FILE = VT_DATA_DIR / "jobs.json"
ENGINE_MODELS_DIR = ENGINE_DIR / "models"

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".wmv", ".ts", ".mts", ".3gp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
ALLOWED_INPUT_EXTS = VIDEO_EXTS | AUDIO_EXTS
SUBTITLE_EXTS = {".srt", ".vtt", ".ass", ".ssa"}

LANGUAGES = [
    {"code": "zh-cn", "name": "中文（简体）"},
    {"code": "zh-tw", "name": "中文（繁体）"},
    {"code": "en", "name": "英语"},
    {"code": "ja", "name": "日语"},
    {"code": "ko", "name": "韩语"},
    {"code": "fr", "name": "法语"},
    {"code": "de", "name": "德语"},
    {"code": "es", "name": "西班牙语"},
    {"code": "ru", "name": "俄语"},
    {"code": "pt", "name": "葡萄牙语"},
    {"code": "it", "name": "意大利语"},
    {"code": "ar", "name": "阿拉伯语"},
    {"code": "vi", "name": "越南语"},
    {"code": "th", "name": "泰语"},
    {"code": "id", "name": "印度尼西亚语"},
    {"code": "ms", "name": "马来语"},
    {"code": "hi", "name": "印地语"},
    {"code": "tr", "name": "土耳其语"},
    {"code": "nl", "name": "荷兰语"},
    {"code": "pl", "name": "波兰语"},
    {"code": "uk", "name": "乌克兰语"},
]

MODELS = [
    {"value": "tiny", "name": "tiny（最快，首次约 75MB）"},
    {"value": "base", "name": "base（较快，首次约 145MB）"},
    {"value": "small", "name": "small（准确度更好，首次约 480MB）"},
    {"value": "medium", "name": "medium（较慢，首次约 1.5GB）"},
    {"value": "large-v3", "name": "large-v3（最准，CPU 很慢，首次约 3GB）"},
]

TRANSLATORS = [
    {"value": 0, "name": "Google 翻译（免费机器翻译，不调用大模型）"},
    {"value": 1, "name": "Microsoft 翻译（免费机器翻译，不调用大模型）"},
]

VOICE_CLONE = "__clone__"
VOICE_PROFILE_PREFIX = "__vp__:"
VOICE_AUTO_NATIVE = "__auto_native__"
ZIPVOICE_TTS_TYPE = 10

# 跨语言配音时，目标语言的母语音色（Edge-TTS 免费，本地不装模型）
NATIVE_VOICES = {
    "zh": "zh-CN-XiaoxiaoNeural",
    "en": "en-US-AriaNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
}

VOICES = [
    {"value": "No", "name": "不配音（只生成字幕/翻译视频，保留原声）"},
    {"value": VOICE_AUTO_NATIVE, "name": "目标语言母语音色（Edge-TTS 自动匹配，跨语言最自然）"},
    {"value": "zh-CN-XiaoxiaoNeural", "name": "中文女声 · 晓晓（Edge-TTS 免费）"},
    {"value": "zh-CN-XiaoyiNeural", "name": "中文女声 · 晓伊（Edge-TTS 免费）"},
    {"value": "zh-CN-YunxiNeural", "name": "中文男声 · 云希（Edge-TTS 免费）"},
    {"value": "zh-CN-YunyangNeural", "name": "中文男声 · 云扬（Edge-TTS 免费）"},
    {"value": "zh-CN-YunjianNeural", "name": "中文男声 · 云健（Edge-TTS 免费）"},
    {"value": "en-US-AriaNeural", "name": "英文女声 · Aria（Edge-TTS 免费）"},
    {"value": "en-US-JennyNeural", "name": "英文女声 · Jenny（Edge-TTS 免费）"},
    {"value": "en-US-GuyNeural", "name": "英文男声 · Guy（Edge-TTS 免费）"},
    {"value": "ja-JP-NanamiNeural", "name": "日文女声 · Nanami（Edge-TTS 免费）"},
    {"value": "ja-JP-KeitaNeural", "name": "日文男声 · Keita（Edge-TTS 免费）"},
    {"value": "ko-KR-SunHiNeural", "name": "韩文女声 · SunHi（Edge-TTS 免费）"},
]




def _dynamic_voices() -> list[dict[str, str]]:
    out: list[dict[str, str]] = [
        {"value": VOICE_CLONE, "name": "多角色自动配音（分离背景音 → 识别说话人 → 每个角色克隆各自音色）"},
    ]
    try:
        for p in voice_learn.list_profiles():
            out.append({
                "value": VOICE_PROFILE_PREFIX + str(p["id"]),
                "name": f"已学习音色 · {p['name']}（ZipVoice 本地克隆）",
            })
    except Exception:
        pass
    return out


def _resolve_voice(voice: str, target_lang: str = "") -> tuple[int, str]:
    """返回 (pyVideoTrans tts_type, engine voice_role)。"""
    v = str(voice or "No").strip() or "No"
    if v == VOICE_CLONE:
        return ZIPVOICE_TTS_TYPE, "clone"
    if v == VOICE_AUTO_NATIVE:
        # 跨语言配音：直接用目标语言的母语音色，避免中文音色说英文带口音
        native = NATIVE_VOICES.get(str(target_lang or "").split("-")[0].lower())
        if native:
            return 0, native
        return 0, "No"
    if v.startswith(VOICE_PROFILE_PREFIX):
        pid = v[len(VOICE_PROFILE_PREFIX):]
        if voice_learn.profile_exists(pid):
            return ZIPVOICE_TTS_TYPE, voice_learn.wav_name_for(pid)
    return 0, v

SUBTITLE_TYPES = [
    {"value": 1, "name": "硬字幕：烧录进画面（推荐）"},
    {"value": 2, "name": "软字幕：内嵌字幕轨，可开关"},
    {"value": 3, "name": "硬字幕 · 双语（原文 + 译文）"},
    {"value": 4, "name": "软字幕 · 双语（原文 + 译文）"},
    {"value": 0, "name": "不嵌入字幕（只保留字幕/音频文件）"},
]

_LOCK = threading.RLock()
_JOBS: list[dict[str, Any]] = []
_PROCS: dict[str, subprocess.Popen] = {}
_CANCEL: set[str] = set()
_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pyvideotrans")
_LOADED = False


def _now() -> str:
    return store.iso()


def _safe_filename(name: str) -> str:
    raw = Path(str(name or "")).name.strip()
    raw = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip(" .")
    if not raw:
        raw = "video.mp4"
    stem, ext = os.path.splitext(raw)
    ext = ext.lower()
    stem = stem[:100].rstrip(" .") or "video"
    return stem + ext


def _ensure_dirs() -> None:
    for d in (VT_DATA_DIR, UPLOAD_DIR, OUTPUT_DIR, TRASH_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _append_log(job: dict[str, Any], text: str) -> None:
    line = str(text or "").rstrip("\r\n")
    if not line:
        return
    job.setdefault("logs", []).append(line[:2000])
    if len(job["logs"]) > 500:
        job["logs"] = job["logs"][-500:]


def _save_jobs() -> None:
    with _LOCK:
        _ensure_dirs()
        # 只保留最近 120 条记录（输出文件不删除）
        if len(_JOBS) > 120:
            keep = _JOBS[:120]
            _JOBS[:] = keep
        store.write_json(JOBS_FILE, _JOBS)


def load_jobs() -> None:
    global _LOADED
    with _LOCK:
        if _LOADED:
            return
        _ensure_dirs()
        raw = store.read_json(JOBS_FILE, [])
        _JOBS.clear()
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                if item.get("status") in ("running", "queued"):
                    item["status"] = "interrupted"
                    item["stage"] = "服务重启，任务被中断"
                    item["finished_at"] = item.get("finished_at") or _now()
                    item["error"] = item.get("error") or "HotVault 服务重启导致任务中断"
                item.pop("pid", None)
                _JOBS.append(item)
        _JOBS.sort(key=lambda j: str(j.get("created_at") or ""), reverse=True)
        _LOADED = True


def _public_job(job: dict[str, Any], include_logs: bool = True) -> dict[str, Any]:
    out = {k: v for k, v in job.items() if k not in ("input_path", "pid")}
    out.pop("logs", None)
    if include_logs:
        out["logs"] = list(job.get("logs") or [])
    return out


def list_jobs(include_logs: bool = False) -> list[dict[str, Any]]:
    load_jobs()
    with _LOCK:
        out = []
        for j in _JOBS:
            item = _public_job(j, include_logs)
            if not include_logs:
                item["logs_tail"] = list(j.get("logs") or [])[-4:]
            out.append(item)
        return out


def get_job(jid: str, include_logs: bool = True) -> dict[str, Any] | None:
    load_jobs()
    with _LOCK:
        job = next((j for j in _JOBS if j.get("id") == jid), None)
        return _public_job(job, include_logs) if job else None


def _model_ready(model_name: str) -> bool:
    mapping = {
        "tiny": "models--Systran--faster-whisper-tiny",
        "base": "models--Systran--faster-whisper-base",
        "small": "models--Systran--faster-whisper-small",
        "medium": "models--Systran--faster-whisper-medium",
        "large-v3": "models--Systran--faster-whisper-large-v3",
    }
    folder = mapping.get(model_name, f"models--Systran--faster-whisper-{model_name}")
    return (ENGINE_MODELS_DIR / folder / "model.bin").exists()


def _engine_version() -> str:
    try:
        text = (ENGINE_DIR / "pyproject.toml").read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'^\s*version\s*=\s*["\']([^"\']+)["\']', text, re.M)
        return m.group(1) if m else ""
    except Exception:
        return ""


def _ffmpeg_info() -> dict[str, Any]:
    candidates = [
        ENGINE_DIR / "ffmpeg" / "ffmpeg.exe",
        ENGINE_DIR / "ffmpeg" / "ffmpeg",
        Path(shutil.which("ffmpeg") or ""),
    ]
    for c in candidates:
        if c and str(c) != "." and Path(c).exists():
            p = Path(c)
            return {"ok": True, "path": str(p), "source": "内置" if "pyvideotrans" in str(p) else "系统 PATH"}
    return {"ok": False, "path": "", "source": "未找到"}


def _multi_speaker_status() -> dict[str, Any]:
    """检查自动多角色配音所需的人声分离 + 说话人识别本地模型。"""
    onnx_dir = ENGINE_MODELS_DIR / "onnx"
    needed = [
        "vocals.fp16.onnx",
        "accompaniment.fp16.onnx",
        "seg_model.onnx",
        "nemo_en_titanet_small.onnx",
        "3dspeaker_speech_eres2net_large_sv_zh-cn_3dspeaker_16k.onnx",
    ]
    missing = [n for n in needed if not (onnx_dir / n).is_file() or (onnx_dir / n).stat().st_size <= 0]
    return {
        "name": "自动多角色流水线（人声/背景音分离 + 说话人识别 + ZipVoice 分角色克隆）",
        "ready": bool(not missing and voice_learn.engine_status().get("ready")),
        "missing": missing,
        "components": {
            "vocal_separation": not any(n in missing for n in ("vocals.fp16.onnx", "accompaniment.fp16.onnx")),
            "speaker_diarization": not any(n in missing for n in ("seg_model.onnx", "nemo_en_titanet_small.onnx", "3dspeaker_speech_eres2net_large_sv_zh-cn_3dspeaker_16k.onnx")),
            "zipvoice_clone": bool(voice_learn.engine_status().get("ready")),
        },
        "supported_languages": ["zh", "en"],
        "note": "导入视频后自动：提取音频 → 分离人声与背景音 → 自动识别说话人角色 → 每个角色学习独立音色 → 按角色配音 → 混回背景音并合成；背景音会保留。",
    }


def engine_info() -> dict[str, Any]:
    load_jobs()
    python_ok = ENGINE_PY.exists()
    cli_ok = CLI_FILE.exists()
    site_pkg = ENGINE_DIR / ".venv" / "Lib" / "site-packages"
    pkg_count = 0
    try:
        pkg_count = sum(1 for p in site_pkg.iterdir() if p.is_dir()) if site_pkg.exists() else 0
    except Exception:
        pkg_count = 0
    ff = _ffmpeg_info()
    try:
        du = shutil.disk_usage(str(paths.ROOT))
        disk = {"free_gb": round(du.free / 1024 ** 3, 1), "total_gb": round(du.total / 1024 ** 3, 1)}
    except Exception:
        disk = {"free_gb": 0, "total_gb": 0}
    models = []
    for m in MODELS:
        models.append({"value": m["value"], "name": m["name"], "ready": _model_ready(m["value"])})
    # 已在运行或排队中的任务数
    active = sum(1 for j in _JOBS if j.get("status") in ("queued", "running"))
    ready = bool(python_ok and cli_ok and pkg_count >= 50)
    voices = list(VOICES)
    dynamic_voices = _dynamic_voices()
    voices[1:1] = dynamic_voices[:1]
    voices.extend(dynamic_voices[1:])
    return {
        "ok": ready,
        "name": "pyVideoTrans",
        "version": _engine_version() or "4.20",
        "path": str(ENGINE_DIR),
        "python": str(ENGINE_PY),
        "python_ok": python_ok,
        "cli_ok": cli_ok,
        "package_count": pkg_count,
        "ffmpeg": ff,
        "disk": disk,
        "models": models,
        "default_model": "small" if _model_ready("small") else "tiny",
        "active_jobs": active,
        "languages": LANGUAGES,
        "translators": TRANSLATORS,
        "voices": voices,
        "voice_modules": {"zipvoice": voice_learn.engine_status(), "multi_speaker": _multi_speaker_status()},
        "voice_profiles": voice_learn.list_profiles(),
        "subtitle_types": SUBTITLE_TYPES,
        "supported_exts": sorted(ALLOWED_INPUT_EXTS),
    }


def _validate_options(opts: dict[str, Any]) -> dict[str, Any]:
    src = str(opts.get("source_lang") or "en").strip()
    tgt = str(opts.get("target_lang") or "zh-cn").strip()
    codes = {x["code"] for x in LANGUAGES}
    if src not in codes:
        src = "en"
    if tgt not in codes:
        tgt = "zh-cn"
    try:
        trim_start = max(0.0, float(opts.get("trim_start") or 0))
    except Exception:
        trim_start = 0.0
    try:
        trim_end = max(0.0, float(opts.get("trim_end") or 0))
    except Exception:
        trim_end = 0.0
    if trim_end > 0 and trim_end <= trim_start:
        raise ValueError("剪辑结束时间必须大于开始时间")
    raw_clip_only = opts.get("clip_only", 0)
    clip_only = bool(raw_clip_only) if isinstance(raw_clip_only, (bool, int)) else str(raw_clip_only).strip().lower() in ("1", "true", "yes", "on")
    if clip_only:
        if trim_start <= 0 and trim_end <= 0:
            raise ValueError("只导出剪辑片段时，请填写开始秒数或结束秒数")
        return {
            "source_lang": src,
            "target_lang": tgt,
            "model_name": "tiny",
            "translate_type": 0,
            "voice_role": "No",
            "subtitle_type": 1,
            "trim_start": trim_start,
            "trim_end": trim_end,
            "clip_only": True,
        }
    if src == tgt:
        raise ValueError("源语言和目标语言不能相同")
    model = str(opts.get("model_name") or "").strip()
    if not model or model not in {x["value"] for x in MODELS}:
        model = "small" if _model_ready("small") else "tiny"
    try:
        translate_type = int(opts.get("translate_type", 0))
    except Exception:
        translate_type = 0
    if translate_type not in (0, 1):
        translate_type = 0
    voice = str(opts.get("voice_role") or VOICE_CLONE).strip() or VOICE_CLONE
    static_voice_values = {x["value"] for x in VOICES}
    is_clone_voice = voice == VOICE_CLONE
    is_profile_voice = voice.startswith(VOICE_PROFILE_PREFIX) and voice_learn.profile_exists(voice[len(VOICE_PROFILE_PREFIX):])
    if voice not in static_voice_values and not is_clone_voice and not is_profile_voice:
        voice = "No"
    if voice == VOICE_AUTO_NATIVE and tgt.split("-")[0] not in NATIVE_VOICES:
        raise ValueError("「目标语言母语音色」目前支持中文 / 英文 / 日语 / 韩语，其他目标语言请在配音音色里直接选具体的 Edge-TTS 音色")
    if (voice == VOICE_CLONE or is_profile_voice):
        if tgt.split("-")[0] not in ("zh", "en"):
            raise ValueError("ZipVoice 音色克隆配音目前只支持中文 / 英文目标语言，请改选 Edge-TTS 或切换目标语言")
        if voice == VOICE_CLONE and src.split("-")[0] not in ("zh", "en"):
            raise ValueError("ZipVoice 自动克隆原人声只支持中文 / 英文源视频；其他语言请用 Edge-TTS，或先上传一段该说话人音色学习后再选「已学习音色」")
        if not voice_learn.engine_status().get("ready"):
            raise ValueError("ZipVoice 音色克隆模型未就绪，请先在视频剪辑与翻译页检查音色学习模块")
    try:
        subtitle_type = int(opts.get("subtitle_type", 1))
    except Exception:
        subtitle_type = 1
    if subtitle_type not in (0, 1, 2, 3, 4):
        subtitle_type = 1
    return {
        "source_lang": src,
        "target_lang": tgt,
        "model_name": model,
        "translate_type": translate_type,
        "voice_role": voice,
        "subtitle_type": subtitle_type,
        "trim_start": trim_start,
        "trim_end": trim_end,
        "clip_only": False,
    }


def _cleanup_stale_uploads() -> None:
    # 清理一天前的上传临时目录（不会删除 outputs）
    try:
        cutoff = time.time() - 86400
        if UPLOAD_DIR.exists():
            for d in UPLOAD_DIR.iterdir():
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass


def new_upload_path(filename: str) -> tuple[str, str, Path]:
    """返回 (job_id, 安全文件名, 上传目标路径)。"""
    load_jobs()
    _cleanup_stale_uploads()
    _ensure_dirs()
    jid = "vt_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    safe = _safe_filename(filename)
    folder = UPLOAD_DIR / jid
    folder.mkdir(parents=True, exist_ok=True)
    return jid, safe, folder / safe


def enqueue_job(jid: str, safe_name: str, input_path: Path, raw_opts: dict[str, Any], upload_mode: str) -> dict[str, Any]:
    load_jobs()
    opts = _validate_options(raw_opts)
    input_path = input_path.resolve()
    if not input_path.exists() or not input_path.is_file():
        raise FileNotFoundError("输入文件不存在")
    if input_path.suffix.lower() not in ALLOWED_INPUT_EXTS:
        raise ValueError(f"不支持的文件类型：{input_path.suffix or '无扩展名'}（支持常见视频/音频）")
    out_dir = (OUTPUT_DIR / jid).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    job = {
        "id": jid,
        "status": "queued",
        "stage": "排队等待执行",
        "progress": 0,
        "filename": safe_name,
        "upload_mode": upload_mode,
        "input_path": str(input_path),
        "input_size": input_path.stat().st_size,
        "output_dir": str(out_dir),
        "options": opts,
        "created_at": _now(),
        "started_at": "",
        "updated_at": _now(),
        "finished_at": "",
        "error": "",
        "logs": [],
        "result_files": [],
    }
    with _LOCK:
        _JOBS.insert(0, job)
        _save_jobs()
    _EXECUTOR.submit(_run_job, jid)
    return _public_job(job)


def _build_cmd(job: dict[str, Any], input_path: Path | str | None = None) -> list[str]:
    o = job["options"]
    tts_type, engine_role = _resolve_voice(o["voice_role"], o["target_lang"])
    cmd = [
        str(ENGINE_PY),
        str(CLI_FILE),
        "--task", "vtv",
        "--name", str(input_path or job["input_path"]),
        "--output-dir", str(job["output_dir"]),
        "--source_language_code", o["source_lang"],
        "--target_language_code", o["target_lang"],
        "--recogn_type", "0",
        "--model_name", o["model_name"],
        "--translate_type", str(o["translate_type"]),
        "--tts_type", str(tts_type),
        "--voice_role", engine_role,
        "--subtitle_type", str(o["subtitle_type"]),
        "--clear_cache",
        "--verbose",
    ]
    _voice_now = str(o.get("voice_role") or "")
    if _voice_now == VOICE_CLONE:
        # 自动多角色配音：先分离人声/背景音 → 自动识别说话人 → 每个角色克隆各自音色配音 → 混回背景音
        cmd += [
            "--is_separate",
            "--uvr_model", "spleeter",
            "--enable_diariz",
            "--nums_diariz", "0",
            "--speaker_model", "built",
            "--voice_autorate",
        ]
    elif _voice_now.startswith(VOICE_PROFILE_PREFIX):
        # 已学习音色也要做人声分离：否则原片背景音乐/环境音会被整条替换掉
        cmd += ["--is_separate", "--uvr_model", "spleeter"]
    elif _voice_now == VOICE_AUTO_NATIVE:
        # 母语音色同样保留原片背景音（分离后混回，人声说话时侧链自动下压 BGM）
        cmd += ["--is_separate", "--uvr_model", "spleeter"]
    return cmd


def _update_stage_from_line(job: dict[str, Any], line: str) -> None:
    low = line.lower()
    progress = int(job.get("progress") or 0)
    # 优先解析类似 35% / [35%] 的进度
    for m in re.finditer(r"(\d{1,3})\s*%", line):
        try:
            pct = int(m.group(1))
            if 0 <= pct <= 100:
                progress = max(progress, min(95, pct))
        except Exception:
            pass
    stage = job.get("stage") or ""
    is_multi_clone = job["options"].get("voice_role") == VOICE_CLONE
    if any(k in low for k in ("separating background music", "separating vocals", "separating background", "separating vocals and background", "人声背景声分离", "分离背景")):
        stage = "① 分离视频音频：提取人声与背景音"
        progress = max(progress, 8)
    if any(k in low for k in ("speaker classification", "speaker diarization", "separating speakers", "说话人分类", "说话人分离", "说话人识别")):
        stage = "② 自动识别说话人角色（本地声纹聚类）"
        progress = max(progress, 28)
    if any(k in low for k in ("recogn", "whisper", "stt", "语音识别", "识别语音", "speech")):
        if is_multi_clone and "说话人" in stage:
            stage = "② 说话人角色识别与语音识别"
        else:
            stage = "语音识别（faster-whisper 本地运行）"
        progress = max(progress, 15)
    if any(k in low for k in ("translate", "翻译")):
        if "字幕" not in stage:
            stage = "字幕翻译（机器翻译通道）"
        progress = max(progress, 45)
    if any(k in low for k in ("tts", "dubb", "配音", "voice_role")):
        v = job["options"].get("voice_role")
        if v != "No":
            if v == VOICE_CLONE:
                stage = "③ 按角色克隆各自音色并配音（ZipVoice）"
            elif str(v).startswith(VOICE_PROFILE_PREFIX):
                stage = "语音合成与配音（ZipVoice 已学习音色）"
            else:
                stage = "语音合成与配音（Edge-TTS）"
            progress = max(progress, 65)
    if any(k in low for k in ("re-embedded background", "re-embed", "重新嵌入背景", "adding background", "混合背景")):
        stage = "④ 混合背景音与视频合成"
        progress = max(progress, 88)
    if any(k in low for k in ("subtitle", "字幕", "merge", "合成", "merge_video", "嵌入")):
        stage = "字幕嵌入与视频合成"
        progress = max(progress, 82)
    if "continuousdubbing" in low or "连续人声重排" in line:
        stage = "④ 连续人声重排（消除逐句静音）"
        progress = max(progress, 86)
    if any(k in low for k in ("success", "finished", "completed", "完成")):
        progress = max(progress, 95)
    job["stage"] = stage
    job["progress"] = progress


def _speaker_summary(out_dir: Path) -> dict[str, Any]:
    """读取引擎导出的角色参考音色信息。"""
    try:
        for p in out_dir.rglob("speaker_roles.json"):
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("speakers"), list):
                return {
                    "speaker_count": int(data.get("speaker_count") or len(data["speakers"])),
                    "speakers": data["speakers"],
                }
    except Exception:
        pass
    return {}


def _scan_outputs(out_dir: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    if not out_dir.exists():
        return files
    for p in sorted(out_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.name.startswith(("~$", ".")):
            continue
        ext = p.suffix.lower()
        if ext in VIDEO_EXTS:
            kind = "video"
        elif ext in AUDIO_EXTS:
            kind = "audio"
        elif ext in SUBTITLE_EXTS:
            kind = "subtitle"
        elif ext in {".txt", ".json", ".log"}:
            kind = "text"
        else:
            continue
        rel = p.relative_to(out_dir).as_posix()
        files.append({
            "name": p.name,
            "rel": rel,
            "size": p.stat().st_size,
            "kind": kind,
        })
    return files


def _kill_proc(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _trim_media(job: dict[str, Any], src: Path) -> Path:
    """用 ffmpeg 剪辑视频/音频片段。clip_only=True 直接输出到成片目录，否则输出到临时工作目录供翻译使用。"""
    o = job["options"]
    start = max(0.0, float(o.get("trim_start") or 0))
    end = max(0.0, float(o.get("trim_end") or 0))
    clip_only = bool(o.get("clip_only"))
    ffmpeg = downloader._media_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg，无法剪辑视频")
    out_dir = Path(job["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    is_audio = src.suffix.lower() in AUDIO_EXTS
    stem = Path(job["filename"]).stem[:80] or "clip"
    ext = ".m4a" if is_audio else ".mp4"
    if clip_only:
        dst = out_dir / f"{stem}_clip{ext}"
    else:
        work_dir = EDIT_TMP_DIR / job["id"]
        work_dir.mkdir(parents=True, exist_ok=True)
        dst = work_dir / f"{stem}_edited{ext}"
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(src)]
    if end > 0:
        cmd += ["-t", f"{max(0.05, end - start):.3f}"]
    if is_audio:
        cmd += ["-vn", "-c:a", "aac", "-b:a", "160k"]
    else:
        cmd += [
            "-map", "0:v:0?", "-map", "0:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        ]
    cmd += [str(dst)]
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"ffmpeg 剪辑执行失败：{e}") from e
    if r.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
        try:
            dst.unlink(missing_ok=True)
        except Exception:
            pass
        tail = " ".join((r.stderr or r.stdout or "").strip().splitlines()[-3:])
        raise RuntimeError(f"ffmpeg 剪辑失败（退出码 {r.returncode}）：{tail[:400]}")
    return dst


def _run_job(jid: str) -> None:
    load_jobs()
    with _LOCK:
        job = next((j for j in _JOBS if j.get("id") == jid), None)
        if not job:
            return
        if jid in _CANCEL:
            job["status"] = "cancelled"
            job["stage"] = "已取消"
            job["finished_at"] = _now()
            _save_jobs()
            return
        job["status"] = "running"
        job["started_at"] = _now()
        job["updated_at"] = _now()
        job["stage"] = "启动 pyVideoTrans"
        job["progress"] = 3
        _append_log(job, f"[HotVault] 启动任务 {jid}：{job['filename']}")
        _save_jobs()

    effective_src = Path(job["input_path"])
    trim_tmp_dir: Path | None = None
    _o = job.get("options") or {}
    _trim_start = float(_o.get("trim_start") or 0)
    _trim_end = float(_o.get("trim_end") or 0)
    _clip_only = bool(_o.get("clip_only"))
    if _trim_start > 0 or _trim_end > 0:
        with _LOCK:
            job["stage"] = "正在剪辑片段（ffmpeg）"
            job["progress"] = 3
            range_txt = f"{_trim_start:.1f}s → {_trim_end:.1f}s" if _trim_end > 0 else f"从 {_trim_start:.1f}s 到结尾"
            _append_log(job, f"[HotVault] 剪辑范围：{range_txt}")
            _save_jobs()
        try:
            trimmed = _trim_media(job, effective_src)
        except Exception as e:  # noqa: BLE001
            with _LOCK:
                job["status"] = "failed"
                job["stage"] = "剪辑失败"
                job["error"] = str(e)[:500]
                job["finished_at"] = _now()
                job["updated_at"] = _now()
                _append_log(job, f"[HotVault] 剪辑失败：{e}")
                _save_jobs()
            return
        if _clip_only:
            results = _scan_outputs(Path(job["output_dir"]))
            with _LOCK:
                job["status"] = "done"
                job["stage"] = "剪辑完成"
                job["progress"] = 100
                job["result_files"] = results
                job["error"] = ""
                job["finished_at"] = _now()
                job["updated_at"] = _now()
                _append_log(job, f"[HotVault] 剪辑完成，共生成 {len(results)} 个文件")
                _save_jobs()
            return
        effective_src = trimmed
        trim_tmp_dir = trimmed.parent
        with _LOCK:
            _append_log(job, f"[HotVault] 剪辑完成，已作为翻译输入：{trimmed.name}")
            _save_jobs()

    # 启动前先检查音轨：完全无声的视频识别不出语音，直接给出明确原因，不浪费模型时间
    audio_info = downloader.probe_video_audio(effective_src)
    if not audio_info.get("unknown") and (not audio_info.get("has_audio") or not audio_info.get("audible")):
        reason = "没有音轨" if not audio_info.get("has_audio") else "音轨完全静音"
        with _LOCK:
            job["status"] = "failed"
            job["stage"] = "无法翻译：视频没有声音"
            job["error"] = f"该文件{reason}（完全无声），识别不到人声，无法生成字幕或翻译；请换一个有声音的视频。"
            job["note"] = "提示：采集时已会自动跳过无声视频，内容库里不会再出现这类文件。"
            job["finished_at"] = _now()
            job["updated_at"] = _now()
            _append_log(job, f"[HotVault] 已跳过：{job['error']}")
            _save_jobs()
        if trim_tmp_dir:
            shutil.rmtree(trim_tmp_dir, ignore_errors=True)
        return
    if audio_info.get("has_audio") and audio_info.get("mean_db") is not None:
        with _LOCK:
            _append_log(job, f"[HotVault] 音轨检测：有声音（平均 {audio_info.get('mean_db')} dB，最大 {audio_info.get('max_db')} dB）")

    try:
        if str(job["options"].get("voice_role") or "") == VOICE_CLONE or str(job["options"].get("voice_role") or "").startswith(VOICE_PROFILE_PREFIX):
            voice_learn.sync_engine_roles()
    except Exception as e:  # noqa: BLE001
        with _LOCK:
            _append_log(job, f"[HotVault] 音色配置同步警告：{e}")

    cmd = _build_cmd(job, effective_src)
    _opts_now = job.get("options") or {}
    _tgt_base = str(_opts_now.get("target_lang") or "").split("-")[0].lower()
    _voice_now = str(_opts_now.get("voice_role") or "")
    if _tgt_base and _tgt_base != "zh" and (_voice_now == VOICE_CLONE or _voice_now.startswith(VOICE_PROFILE_PREFIX)):
        _tip = (
            "提示：当前用克隆音色配非中文配音，克隆音色说外语通常偏慢、带口音，"
            "成片很可能需要把语音提速并延长视频末尾。若希望英文像母语者一样自然，"
            "可在「配音音色」里改选「目标语言母语音色」。"
        )
        with _LOCK:
            job["note"] = _tip
            _append_log(job, "[HotVault] " + _tip)
            _save_jobs()
    with _LOCK:
        _append_log(job, "[HotVault] 命令：" + " ".join(f'"{c}"' if " " in c else c for c in cmd[1:]))
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # 国内网络优先走 HuggingFace 镜像下载 faster-whisper 模型
    env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    env.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    # 音频工程参数（可在“设置”里改 settings.json 后生效，也可用环境变量直接覆盖）
    try:
        _au = (store.load_settings() or {}).get("audio") or {}
    except Exception:  # noqa: BLE001
        _au = {}
    env.setdefault("HV_LOUDNESS_NORMALIZE", "1" if _au.get("loudness_normalize", True) else "0")
    env.setdefault("HV_LOUDNESS_TARGET", str(_au.get("loudness_target", -16.0)))
    env.setdefault("HV_AUDIO_BITRATE", str(_au.get("audio_bitrate", "192k")))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(ENGINE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            creationflags=creationflags,
        )
    except Exception as e:  # noqa: BLE001
        with _LOCK:
            job["status"] = "failed"
            job["stage"] = "启动失败"
            job["error"] = str(e)[:500]
            job["finished_at"] = _now()
            job["updated_at"] = _now()
            _append_log(job, f"[HotVault] 启动失败：{e}")
            _save_jobs()
        return

    with _LOCK:
        _PROCS[jid] = proc
        job["pid"] = proc.pid
        job["updated_at"] = _now()
        _save_jobs()

    last_save = time.time()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            with _LOCK:
                if jid not in _PROCS:
                    break
                _append_log(job, line)
                before = (job.get("stage"), job.get("progress"))
                _update_stage_from_line(job, line)
                job["updated_at"] = _now()
                persist = (job.get("stage"), job.get("progress")) != before or time.time() - last_save > 1.5
                if persist:
                    _save_jobs()
                    last_save = time.time()
        rc = proc.wait()
    except Exception as e:  # noqa: BLE001
        rc = -1
        with _LOCK:
            _append_log(job, f"[HotVault] 读取日志异常：{e}")
    finally:
        cancelled = jid in _CANCEL
        with _LOCK:
            _PROCS.pop(jid, None)
            _CANCEL.discard(jid)
            job.pop("pid", None)
            if cancelled:
                job["status"] = "cancelled"
                job["stage"] = "已取消"
                job["error"] = ""
                job["finished_at"] = _now()
                job["updated_at"] = _now()
                _append_log(job, "[HotVault] 任务已被用户取消")
                _save_jobs()
            else:
                results = _scan_outputs(Path(job["output_dir"]))
                log_tail = "\n".join(str(x) for x in (job.get("logs") or [])[-80:])
                no_speech = (
                    "没有识别到任何说话声" in log_tail
                    or "duration_after_vad=0.0" in log_tail
                    or "no speech" in log_tail.lower()
                )
                if rc == 0 and results:
                    spk = _speaker_summary(Path(job["output_dir"]))
                    if spk:
                        job.update(spk)
                    job["status"] = "done"
                    if job["options"].get("voice_role") == VOICE_CLONE and spk.get("speaker_count"):
                        job["stage"] = f"多角色配音完成（识别到 {spk['speaker_count']} 个角色）"
                    else:
                        job["stage"] = "翻译完成"
                    job["progress"] = 100
                    job["returncode"] = rc
                    job["result_files"] = results
                    job["finished_at"] = _now()
                    job["updated_at"] = _now()
                    _append_log(job, f"[HotVault] 任务完成，共生成 {len(results)} 个文件")
                elif no_speech:
                    # 有音轨但没有人声（纯音乐/环境声/语言不符）：保留原视频，明确说明，不再笼统报退出码 1
                    src = effective_src
                    out_dir = Path(job["output_dir"])
                    out_dir.mkdir(parents=True, exist_ok=True)
                    dst = out_dir / src.name
                    try:
                        if src.exists() and not dst.exists():
                            shutil.copy2(src, dst)
                        results = _scan_outputs(out_dir)
                    except Exception as e:  # noqa: BLE001
                        _append_log(job, f"[HotVault] 复制原视频失败：{e}")
                    job["status"] = "done"
                    job["stage"] = "未检测到说话声，已保留原视频"
                    job["progress"] = 100
                    job["returncode"] = rc
                    job["result_files"] = results
                    job["error"] = ""
                    job["note"] = "没有识别到说话声（可能是纯音乐、环境声，或所选语言与视频不符），因此没有生成字幕/配音；原视频已原样保留，可直接播放，无需翻译。"
                    job["finished_at"] = _now()
                    job["updated_at"] = _now()
                    _append_log(job, "[HotVault] 检测到视频有声音但没有人声，已保留原视频并结束任务（未生成字幕）")
                else:
                    job["status"] = "failed"
                    job["stage"] = "处理失败"
                    job["returncode"] = rc
                    job["result_files"] = results
                    job["finished_at"] = _now()
                    job["updated_at"] = _now()
                    job["error"] = (
                        f"pyVideoTrans 退出码 {rc}，没有生成输出文件" if rc == 0
                        else f"pyVideoTrans 退出码 {rc}，请查看运行日志"
                    )
                    _append_log(job, f"[HotVault] {job['error']}")
                _save_jobs()
        if trim_tmp_dir:
            shutil.rmtree(trim_tmp_dir, ignore_errors=True)


def cancel_job(jid: str) -> bool:
    load_jobs()
    with _LOCK:
        job = next((j for j in _JOBS if j.get("id") == jid), None)
        if not job or job.get("status") not in ("queued", "running"):
            return False
        _CANCEL.add(jid)
        proc = _PROCS.get(jid)
        if proc and job.get("status") == "running":
            _append_log(job, "[HotVault] 收到取消请求，正在结束进程…")
            job["stage"] = "正在取消…"
            job["updated_at"] = _now()
            _save_jobs()
            _kill_proc(proc)
            return True
        if job.get("status") == "queued":
            job["status"] = "cancelled"
            job["stage"] = "已取消"
            job["finished_at"] = _now()
            job["updated_at"] = _now()
            _save_jobs()
            return True
    return False


def delete_job(jid: str) -> bool:
    load_jobs()
    with _LOCK:
        job = next((j for j in _JOBS if j.get("id") == jid), None)
        if not job:
            return False
        if job.get("status") in ("queued", "running"):
            raise ValueError("任务仍在运行，请先取消")
        _JOBS.remove(job)
        _save_jobs()
    # 输出移动到回收目录，避免用户误删后无法找回
    for src in (Path(job.get("output_dir") or ""), UPLOAD_DIR / jid):
        try:
            if src.exists() and src.is_dir():
                dst = TRASH_DIR / jid / src.name
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists():
                    shutil.rmtree(dst, ignore_errors=True)
                shutil.move(str(src), str(dst))
        except Exception:
            pass
    return True


def test_engine() -> dict[str, Any]:
    """快速检查 pyvideotrans CLI 是否可执行（不跑视频任务）。"""
    if not ENGINE_PY.exists() or not CLI_FILE.exists():
        return {"ok": False, "detail": "pyvideotrans 环境未就绪：缺少 .venv Python 或 cli.py"}
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        p = subprocess.run(
            [str(ENGINE_PY), str(CLI_FILE), "--list", "providers"],
            cwd=str(ENGINE_DIR), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=45, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        out = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
        ok = p.returncode == 0
        first = "\n".join([ln for ln in out.splitlines() if ln.strip()][:6])
        return {"ok": ok, "detail": first[:400] if first else f"退出码 {p.returncode}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": str(e)[:300]}