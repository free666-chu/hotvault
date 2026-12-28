"""Install / repair offline Argos Translate language models inside HotVault/engines/argos.

Usage:
    .venv\\Scripts\\python.exe scripts\\install_argos_models.py
    .venv\\Scripts\\python.exe scripts\\install_argos_models.py ja->en ko->en
"""
from __future__ import annotations

import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
ARGOS_DIR = ROOT / "engines" / "argos"
PKG_DIR = ARGOS_DIR / "packages"
DL_DIR = ARGOS_DIR / "downloads"

DEFAULT_PAIRS = [
    "en->zh",  # English -> Simplified Chinese (core)
    "zh->en",  # Chinese -> English (also helps Traditional -> Simplified via pivot)
    "ja->en",
    "ko->en",
    "fr->en",
    "de->en",
    "ru->en",
]
URL_TEMPLATE = "https://argos-net.com/v1/translate-{f}_{t}-{v}.argosmodel"


def _prepare():
    PKG_DIR.mkdir(parents=True, exist_ok=True)
    DL_DIR.mkdir(parents=True, exist_ok=True)
    import argostranslate.settings as s

    s.package_dirs = [PKG_DIR]
    s.package_data_dir = PKG_DIR
    s.downloads_dir = DL_DIR
    return s


def _installed_pairs() -> set[tuple[str, str]]:
    out = set()
    for d in PKG_DIR.iterdir() if PKG_DIR.exists() else []:
        if not d.is_dir():
            continue
        meta = d / "metadata.json"
        if meta.exists():
            try:
                import json

                m = json.loads(meta.read_text(encoding="utf-8"))
                out.add((m.get("from_code", ""), m.get("to_code", "")))
            except Exception:
                pass
    return out


def _download_pair(pair: str):
    from_code, to_code = pair.split("->")
    installed = _installed_pairs()
    if (from_code, to_code) in installed:
        return f"skip {pair} (already installed)"
    import argostranslate.package as p

    avail = [x for x in p.get_available_packages() if x.from_code == from_code and x.to_code == to_code]
    if not avail:
        return f"missing {pair} (not in Argos index)"
    pkg = avail[0]
    url = pkg.links[0]
    dest = DL_DIR / f"translate-{from_code}_{to_code}-{pkg.package_version}.argosmodel"
    if not dest.exists():
        t0 = time.time()
        with requests.get(url, stream=True, timeout=180) as r:
            r.raise_for_status()
            total = 0
            with open(dest, "wb") as f:
                for ch in r.iter_content(1024 * 1024):
                    if ch:
                        f.write(ch)
                        total += len(ch)
        note = f"downloaded {total / 1024 / 1024:.1f}MB in {time.time() - t0:.1f}s"
    else:
        note = "cached"
    if not zipfile.is_zipfile(dest):
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"invalid archive for {pair}")
    p.install_from_path(dest)
    try:
        dest.unlink()
    except Exception:
        pass
    return f"installed {pair} ({note})"


def main():
    _prepare()
    import argostranslate.package as p

    p.update_package_index()
    wanted = sys.argv[1:] or DEFAULT_PAIRS
    ok = True
    with ThreadPoolExecutor(max_workers=3) as ex:
        for line in ex.map(_download_pair, wanted):
            print(line, flush=True)
            if line.startswith(("missing", "error")):
                ok = False
    print("pairs now:", sorted(_installed_pairs()), flush=True)
    # make minisbd cache self-contained under engines/argos/minisbd later when used.
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()