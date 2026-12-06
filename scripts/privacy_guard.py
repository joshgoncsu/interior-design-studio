#!/usr/bin/env python3
"""Privacy guard for the PUBLIC engine repo (SPEC §14, CAP-16, GT-08).

Blocks a commit (pre-commit hook) or a CI run when files would leak real house data:

  PRIV-EXT   photos, scans, 3D captures, PDFs and other capture formats
  PRIV-BIN   any other binary file
  PRIV-LFS   Git LFS pointer files (real evidence lives in the private repo)
  PRIV-PROV  model data with real-capture provenance (src: tape/scan/photo/doc/owner)
             outside the synthetic sample house, tests, schema and spec
  PRIV-ADDR  text that looks like a street address, or a city with state and ZIP code
  PRIV-DENY  any string from the private denylist (address, names, town...)

Matched text is never printed, because CI logs on a public repo are public.

Denylist lookup, first found wins:
  --denylist FILE, $IDS_DENYLIST_FILE, $PRIVACY_DENYLIST (newline-separated text, e.g. a CI secret),
  ../interior-design-studio-data/privacy/denylist.txt next to this repo,
  ~/.config/interior-design-studio/denylist.txt

Exceptions: `.privacy-allow` at the repo root lists glob patterns that may hold
binary or capture-format files (e.g. viewer icons). Denylist and address checks
still apply to them.

Usage:
  python scripts/privacy_guard.py --staged     # pre-commit: checks the staged versions
  python scripts/privacy_guard.py --all        # CI: checks every tracked file
  python scripts/privacy_guard.py FILE...      # check specific files
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

CAPTURE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".tif", ".tiff", ".bmp", ".raw", ".dng",
    ".pdf", ".usdz", ".usd", ".usda", ".usdc", ".obj", ".ply", ".glb", ".gltf", ".fbx", ".stl", ".dae",
    ".las", ".laz", ".e57", ".pts", ".xyz", ".dxf", ".dwg", ".mp4", ".mov", ".m4v", ".avi",
    ".docx", ".xlsx", ".pptx", ".zip",
}

# Paths where synthetic model data and examples with provenance are expected.
PROVENANCE_OK = [
    "sample-house/*", "tests/*", "schema/*", "docs/*", "agents/*",
    "SPEC.md", "README.md", "SKILL.md",
]

REAL_PROVENANCE = re.compile(r"""["']?\bsrc["']?\s*:\s*["']?(tape|scan|photo|doc|owner)\b""")
LFS_POINTER = b"version https://git-lfs.github.com/spec"
STREET = re.compile(
    r"(?<![\w-])\d{2,6}\s+(?:[A-Z][a-z]+\s+){1,3}"
    r"(?:Drive|Dr|Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Court|Ct|Way|Boulevard|Blvd|Place|Pl|"
    r"Circle|Cir|Terrace|Ter|Parkway|Pkwy|Trail|Trl|Highway|Hwy)\b"
)
CITY_STATE_ZIP = re.compile(r"\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)*,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")

DATA_REPO_NAME = "interior-design-studio-data"


@dataclass
class Block:
    code: str
    path: str
    detail: str

    def line(self) -> str:
        return f"BLOCK {self.code}: {self.path}: {self.detail}"


# --------------------------------------------------------------------------- inputs

def git(*args: str, cwd: Path) -> bytes:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True).stdout


def repo_root(start: Path) -> Path:
    return Path(git("rev-parse", "--show-toplevel", cwd=start).decode().strip())


def staged_files(root: Path) -> list[tuple[str, bytes]]:
    names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", cwd=root).decode().split("\0")
    return [(n, git("show", f":{n}", cwd=root)) for n in names if n]


def tracked_files(root: Path) -> list[tuple[str, bytes]]:
    names = git("ls-files", "-z", cwd=root).decode().split("\0")
    return [(n, (root / n).read_bytes()) for n in names if n and (root / n).is_file()]


def load_denylist(root: Path, explicit: Path | None) -> tuple[list[str], str]:
    """Return (entries, where they came from). Entries are lower-cased."""
    candidates: list[tuple[str, str | None]] = []
    if explicit:
        candidates.append((str(explicit), explicit.read_text(encoding="utf-8")))
    if os.environ.get("IDS_DENYLIST_FILE"):
        p = Path(os.environ["IDS_DENYLIST_FILE"]).expanduser()
        candidates.append((str(p), p.read_text(encoding="utf-8") if p.is_file() else None))
    if os.environ.get("PRIVACY_DENYLIST"):
        candidates.append(("$PRIVACY_DENYLIST", os.environ["PRIVACY_DENYLIST"]))
    for p in (root.parent / DATA_REPO_NAME / "privacy" / "denylist.txt",
              Path.home() / ".config" / "interior-design-studio" / "denylist.txt"):
        candidates.append((str(p), p.read_text(encoding="utf-8") if p.is_file() else None))
    for where, text in candidates:
        if text is None:
            continue
        entries = [ln.strip().lower() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if entries:
            return entries, where
    return [], ""


def load_allow(root: Path) -> list[str]:
    p = root / ".privacy-allow"
    if not p.is_file():
        return []
    return [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


# --------------------------------------------------------------------------- checks

def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, pat) for pat in patterns)


def check_file(path: str, content: bytes, denylist: list[str], allow: list[str]) -> list[Block]:
    blocks: list[Block] = []
    allowed_binary = matches(path, allow)
    ext = Path(path).suffix.lower()

    if content.startswith(LFS_POINTER):
        blocks.append(Block("PRIV-LFS", path, "Git LFS pointer; evidence belongs in the private data repo"))
    if ext in CAPTURE_EXTENSIONS and not allowed_binary:
        blocks.append(Block("PRIV-EXT", path, f"'{ext}' files (photos, scans, documents) are not allowed in the engine repo"))
    is_binary = b"\0" in content[:8192]
    if is_binary and ext not in CAPTURE_EXTENSIONS and not allowed_binary:
        blocks.append(Block("PRIV-BIN", path, "binary file; add it to .privacy-allow only if it holds no house data"))

    lowered_path = path.lower()
    for i, entry in enumerate(denylist, start=1):
        if entry in lowered_path:
            blocks.append(Block("PRIV-DENY", path, f"file path matches private denylist entry #{i}"))

    if is_binary:
        return blocks
    text = content.decode("utf-8", errors="replace")
    lowered = text.lower()
    lines = text.splitlines()

    for i, entry in enumerate(denylist, start=1):
        if entry in lowered:
            line_no = next((n for n, ln in enumerate(lines, 1) if entry in ln.lower()), 0)
            blocks.append(Block("PRIV-DENY", path, f"line {line_no} matches private denylist entry #{i}"))

    for n, ln in enumerate(lines, 1):
        if STREET.search(ln) or CITY_STATE_ZIP.search(ln):
            blocks.append(Block("PRIV-ADDR", path, f"line {n} looks like a street address or city/state/ZIP"))

    if not matches(path, PROVENANCE_OK) and ext in {".yaml", ".yml", ".json", ".md", ".txt", ".csv"}:
        for n, ln in enumerate(lines, 1):
            if REAL_PROVENANCE.search(ln):
                blocks.append(Block("PRIV-PROV", path,
                                    f"line {n} has real-capture provenance; house model data belongs in the private data repo"))
                break
    return blocks


def scan(files: list[tuple[str, bytes]], denylist: list[str], allow: list[str]) -> list[Block]:
    out: list[Block] = []
    for path, content in files:
        out.extend(check_file(path, content, denylist, allow))
    return out


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Block house data from the public engine repo.")
    parser.add_argument("--staged", action="store_true", help="check staged files (pre-commit)")
    parser.add_argument("--all", action="store_true", help="check every tracked file (CI)")
    parser.add_argument("files", nargs="*", help="check these files")
    parser.add_argument("--denylist", type=Path, help="denylist file (one private string per line)")
    args = parser.parse_args(argv)
    if sum([args.staged, args.all, bool(args.files)]) != 1:
        parser.error("use exactly one of --staged, --all, or a list of files")

    root = repo_root(Path.cwd())
    if args.staged:
        files = staged_files(root)
    elif args.all:
        files = tracked_files(root)
    else:
        files = [(str(Path(f)), Path(f).read_bytes()) for f in args.files]

    denylist, source = load_denylist(root, args.denylist)
    if denylist:
        print(f"privacy guard: {len(denylist)} denylist entries loaded", file=sys.stderr)
    else:
        print("privacy guard: WARN no denylist found; only pattern checks ran (see SPEC §14)", file=sys.stderr)

    blocks = scan(files, denylist, load_allow(root))
    for b in blocks:
        print(b.line())
    print(f"privacy guard: {len(files)} files checked, {len(blocks)} blocked", file=sys.stderr)
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
