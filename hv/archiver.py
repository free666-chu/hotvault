from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import paths

_CACHE = {"version": None, "checked_at": 0}


def _cli() -> str:
    exe = paths.VENV_SCRIPTS / "archivebox.exe"
    return str(exe) if exe.exists() else "archivebox"


def _abxdl() -> str:
    exe = paths.VENV_SCRIPTS / "abx-dl.exe"
    return str(exe) if exe.exists() else "abx-dl"


def _env() -> dict:
    env = os.environ.copy()
    env["PATH"] = str(paths.VENV_SCRIPTS) + os.pathsep + env.get("PATH", "")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["NO_COLOR"] = "1"
    return env


def engine_version(refresh: bool = False) -> str:
    if not refresh and _CACHE["version"] and time.time() - _CACHE["checked_at"] < 300:
        return _CACHE["version"]
    try:
        r = subprocess.run([_cli(), "--version"], capture_output=True, timeout=30, env=_env(), encoding="utf-8", errors="replace")
        out = (r.stdout or "").strip().splitlines()
        ver = out[-1].strip() if out else ""
        _CACHE["version"] = ver or "0.9.77"
    except Exception:
        _CACHE["version"] = "0.9.77"
    _CACHE["checked_at"] = time.time()
    return _CACHE["version"]


def collection_info() -> dict:
    db = paths.ARCHIVEBOX_DIR / "index.sqlite3"
    crawls = 0
    snapshots = 0
    if db.exists():
        try:
            import sqlite3
            con = sqlite3.connect(str(db), timeout=2)
            try:
                crawls = con.execute("select count(*) from crawls_crawl").fetchone()[0]
            except Exception:
                pass
            try:
                snapshots = con.execute("select count(*) from core_snapshot").fetchone()[0]
            except Exception:
                pass
            con.close()
        except Exception:
            pass
    # topic-level ArchiveBox snapshots live under data/archivebox/topic_snapshots/<date>/<topic>/ArchiveBox;
    # legacy output/*/*/原版/ArchiveBox is still counted for compatibility.
    topic_snaps = 0
    warc_count = 0
    total_bytes = 0
    snap_roots = []
    ts_root = paths.ARCHIVEBOX_DIR / "topic_snapshots"
    if ts_root.exists():
        snap_roots.extend([p for p in ts_root.glob("*/*/ArchiveBox") if p.is_dir()])
    if paths.OUTPUT_DIR.exists():
        snap_roots.extend([p for p in paths.OUTPUT_DIR.glob("*/*/原版/ArchiveBox") if p.is_dir()])
    for root in snap_roots:
        if (root / "index.jsonl").exists():
            topic_snaps += 1
        warc_count += sum(1 for w in (root / "wget" / "warc").glob("*") if w.is_file()) if (root / "wget" / "warc").exists() else 0
        for f in root.rglob("*"):
            if f.is_file():
                try:
                    total_bytes += f.stat().st_size
                except OSError:
                    pass
    return {
        "version": engine_version(),
        "initialized": db.exists(),
        "data_dir": str(paths.ARCHIVEBOX_DIR),
        "crawls": crawls,
        "snapshots": snapshots,
        "topic_snapshots": topic_snaps,
        "warc_files": warc_count,
        "snapshot_bytes": total_bytes,
        "plugins": ["wget(网页+WARC)", "title", "htmltotext", "hashes", "favicon"],
    }


def take_snapshot(url: str, out_dir: Path, timeout: int = 75, log=None) -> dict:
    """Run ArchiveBox's abx-dl snapshot (single URL) into out_dir."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cmd = [
        _abxdl(), "dl",
        "-d", str(out_dir),
        "--no-install",
        "--timeout", str(int(timeout)),
        "--plugins=wget,title,htmltotext,hashes,favicon",
        "--disable=chrome,archivewebpage,ublock,istilldontcareaboutcookies,twocaptcha",
        url,
    ]
    if log:
        log("ArchiveBox 快照启动 (wget + WARC + 文本提取)")
    try:
        r = subprocess.run(
            cmd,
            cwd=str(paths.ROOT),
            env=_env(),
            capture_output=True,
            timeout=timeout + 40,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rc = r.returncode
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "ArchiveBox 快照超时", "elapsed": round(time.time() - t0, 1)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"ArchiveBox 调用失败: {e}", "elapsed": round(time.time() - t0, 1)}

    results = {"succeeded": 0, "failed": 0, "noresults": 0}
    index = out_dir / "index.jsonl"
    if index.exists():
        try:
            for line in index.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("type") == "ArchiveResult":
                    st = rec.get("status", "")
                    if st in results:
                        results[st] += 1
        except Exception:
            pass
    files = sum(1 for f in out_dir.rglob("*") if f.is_file())
    ok = index.exists() and files >= 2 and results.get("succeeded", 0) >= 1
    elapsed = round(time.time() - t0, 1)
    if log:
        log(f"ArchiveBox 快照{'完成' if ok else '部分完成'}: {results}，{files} 个文件，{elapsed}s (rc={rc})")
    return {"ok": ok, "rc": rc, "elapsed": elapsed, "results": results, "files": files}


def test_engine() -> dict:
    """Lightweight engine self-check without touching the network."""
    info = collection_info()
    exe_ok = (paths.VENV_SCRIPTS / "archivebox.exe").exists()
    abx_ok = (paths.VENV_SCRIPTS / "abx-dl.exe").exists()
    wget_ok = (paths.VENV_SCRIPTS / "wget.exe").exists()
    return {"ok": bool(exe_ok and abx_ok and info["initialized"]), "archivebox": info["version"], "cli": exe_ok, "abx_dl": abx_ok, "wget": wget_ok, "collection": info}