#!/usr/bin/env python3
"""Build the private fingerprint list for the privacy guard (SPEC §11.2, §14, rule PRIV-PRINT).

Reads every text file in the data repo (*.yaml, *.json and *.md anywhere, except under privacy/, ci/, .github/ and .git/:
precise numbers also turn up in evidence JSON, decision logs and notes), collects every number with 2 or more
decimals (not numbers below 1), and writes them sorted and unique, one per line. The list is a
private file: this script refuses to write it inside the engine repo.

Afterwards it lists, by file and line only (never the value), every tracked file of the engine repo
that already contains one of the numbers. Those numbers are kept in the list. The orchestrator
judges whether each hit is a leak or a coincidence (for example a standard dimension).

Usage:
  python scripts/make_fingerprints.py DATA_DIR [--out PATH]
Default --out: ~/.config/interior-design-studio/fingerprints.txt
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from privacy_guard import TOKEN

ENGINE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = Path.home() / ".config" / "interior-design-studio" / "fingerprints.txt"
PRECISE = re.compile(r"\d+\.\d{2,}")


TEXT_SUFFIXES = {".yaml", ".json", ".md"}
SKIP_DIRS = {"privacy", "ci", ".github", ".git"}  # the private lists themselves, CI config, git internals


def model_files(data_dir: Path) -> list[Path]:
    """Every *.yaml, *.json and *.md file anywhere in the data repo except under privacy/, ci/, .github/ and .git/."""
    return sorted(f for f in data_dir.rglob("*")
                  if f.is_file() and f.suffix.lower() in TEXT_SUFFIXES and not SKIP_DIRS & set(f.relative_to(data_dir).parts[:-1]))


def collect(files: list[Path]) -> list[str]:
    """Unique numbers with 2 or more decimals, as written, sorted by value then text. Numbers below 1 (0.25, 0.75)
    are left out: they are generic fractions, not fingerprints of this house."""
    found: set[str] = set()
    for f in files:
        for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
            found.update(m.group() for m in TOKEN.finditer(ln) if PRECISE.fullmatch(m.group()) and float(m.group()) >= 1)
    return sorted(found, key=lambda s: (float(s), s))


def inside(path: Path, root: Path) -> bool:
    p, r = path.expanduser().resolve(), root.resolve()
    return p == r or r in p.parents


def _common_dir(folder: Path) -> Path | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=folder, check=True,
                             capture_output=True, text=True).stdout.strip()
    except (subprocess.CalledProcessError, OSError):
        return None
    return (folder / out).resolve() if out else None


def in_engine_repo(path: Path, engine_root: Path) -> bool:
    """True when `path` (already resolved) is in the engine checkout, or in any other worktree or the main
    checkout of the same repository: its nearest existing parent shares the engine's git common dir."""
    if inside(path, engine_root):
        return True
    parent = path.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    mine, theirs = _common_dir(engine_root), _common_dir(parent) if parent.is_dir() else None
    return mine is not None and theirs is not None and (mine == theirs or inside(path, mine))


def tracked_hits(root: Path, numbers: set[str]) -> list[tuple[str, int]]:
    """(file, line) pairs in the engine repo's tracked text files that contain one of the numbers."""
    names = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True).stdout.decode().split("\0")
    hits = []
    for name in filter(None, names):
        p = root / name
        if not p.is_file():
            continue
        data = p.read_bytes()
        if b"\0" in data[:8192]:
            continue
        for n, ln in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if any(m.group() in numbers for m in TOKEN.finditer(ln)):
                hits.append((name, n))
    return hits


def main(argv: list[str] | None = None, engine_root: Path = ENGINE_ROOT) -> int:
    ap = argparse.ArgumentParser(description="Write the private fingerprint list from the data repo's model.")
    ap.add_argument("data_dir", type=Path)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    out = args.out.expanduser().resolve()  # one path, used for the check and for the write
    if in_engine_repo(out, engine_root):
        print("make_fingerprints: ERROR the fingerprint list is private and must not be written inside the engine repo",
              file=sys.stderr)
        return 2
    if not args.data_dir.is_dir():
        print(f"make_fingerprints: ERROR {args.data_dir} is not a folder", file=sys.stderr)
        return 2
    files = model_files(args.data_dir)
    if not files:
        print("make_fingerprints: ERROR no .yaml, .json or .md files found in the data folder", file=sys.stderr)
        return 2
    numbers = collect(files)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("# private fingerprints: numbers with 2+ decimals from the real model (never commit)\n"
                        + "".join(f"{n}\n" for n in numbers), encoding="utf-8")
    print(f"make_fingerprints: {len(numbers)} numbers from {len(files)} files written to {out}")
    hits = tracked_hits(engine_root, set(numbers))
    if hits:
        print(f"make_fingerprints: {len(hits)} place(s) in the engine repo already contain one of the numbers "
              "(file:line only; judge each as a leak or a coincidence):")
        for name, n in hits:
            print(f"  {name}:{n}")
    else:
        print("make_fingerprints: no tracked file in the engine repo contains any of the numbers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
