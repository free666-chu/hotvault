import asyncio
import hashlib
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hv import translator  # noqa: E402

lh = translator._lh()
lh["backend"].get_translator_class(".pdf", file_path=None)

import httpx  # noqa: E402
from babeldoc.assets import assets  # noqa: E402
from babeldoc import const  # noqa: E402

CONCURRENCY = 6
RETRIES = 4


def build_jobs():
    jobs = []
    for name, meta in assets.EMBEDDING_FONT_METADATA.items():
        url = assets.FONT_URL_BY_UPSTREAM["modelscope"](name)
        jobs.append(("fonts", name, url, meta["sha3_256"]))
    for name, meta in assets.CMAP_METADATA.items():
        if "modelscope" in assets.CMAP_URL_BY_UPSTREAM:
            url = assets.CMAP_URL_BY_UPSTREAM["modelscope"](name)
        else:
            url = assets.CMAP_URL_BY_UPSTREAM["huggingface"](name)
        jobs.append(("cmap", name, url, meta["sha3_256"]))
    jobs.append(
        (
            "models",
            "doclayout_yolo_docstructbench_imgsz1024.onnx",
            assets.DOC_LAYOUT_ONNX_MODEL_URL["modelscope"],
            assets.DOCLAYOUT_YOLO_DOCSTRUCTBENCH_IMGSZ1024ONNX_SHA3_256,
        )
    )
    return jobs


def prepare_tiktoken():
    tiktoken_dir = Path(const.TIKTOKEN_CACHE_FOLDER)
    tiktoken_dir.mkdir(parents=True, exist_ok=True)
    src = ROOT / "engines" / "lingua_haru" / "assets" / "models" / "tiktoken" / "o200k_base.tiktoken"
    for name, sha3 in assets.TIKTOKEN_CACHES.items():
        dst = tiktoken_dir / name
        if dst.exists() and hashlib.sha3_256(dst.read_bytes()).hexdigest() == sha3:
            print(f"[tiktoken] ok {name}", flush=True)
            continue
        if src.exists() and hashlib.sha3_256(src.read_bytes()).hexdigest() == sha3:
            shutil.copyfile(src, dst)
            print(f"[tiktoken] copied {src.name} -> {dst.name}", flush=True)
        else:
            print(f"[tiktoken] MISSING {name}", flush=True)


async def fetch_one(client, sem, job, counter, total):
    kind, name, url, sha3 = job
    path = assets.get_cache_file_path(name, kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    if assets.verify_file(path, sha3):
        counter["skipped"] += 1
        return True
    last_err = None
    for attempt in range(1, RETRIES + 1):
        try:
            async with sem:
                resp = await client.get(url, follow_redirects=True)
                resp.raise_for_status()
                data = resp.content
            path.write_bytes(data)
            if assets.verify_file(path, sha3):
                counter["done"] += 1
                print(
                    f"[{counter['done'] + counter['skipped']}/{total}] {kind}/{name} "
                    f"{len(data) / 1024 / 1024:.1f}MB",
                    flush=True,
                )
                return True
            path.unlink(missing_ok=True)
            last_err = "sha3 mismatch"
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {str(exc)[:120]}"
        await asyncio.sleep(2 * attempt)
    counter["failed"].append((kind, name, last_err))
    print(f"[FAILED] {kind}/{name}: {last_err}", flush=True)
    return False


async def main():
    prepare_tiktoken()
    jobs = build_jobs()
    total = len(jobs)
    print(f"total jobs: {total}", flush=True)
    counter = {"done": 0, "skipped": 0, "failed": []}
    t0 = time.time()
    timeout = httpx.Timeout(240.0, connect=20.0)
    limits = httpx.Limits(max_connections=CONCURRENCY, max_keepalive_connections=CONCURRENCY)
    sem = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:
        results = await asyncio.gather(*[fetch_one(client, sem, j, counter, total) for j in jobs])
    print(
        f"SUMMARY ok={sum(1 for r in results if r)} skipped={counter['skipped']} "
        f"failed={len(counter['failed'])} elapsed={time.time() - t0:.1f}s",
        flush=True,
    )
    for item in counter["failed"]:
        print("FAILED:", item, flush=True)
    return 0 if not counter["failed"] else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))