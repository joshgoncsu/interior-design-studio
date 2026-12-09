#!/usr/bin/env python3
"""Privacy guard for the PUBLIC engine repo (SPEC §14, CAP-16, GT-08).

Blocks a commit (pre-commit and commit-msg hooks) or a CI run when content would
leak real house data:

  PRIV-EXT   photos, scans, 3D captures, PDFs, office files, archives, by extension
             or by file signature (a renamed PDF is still a PDF)
  PRIV-BIN   any other binary file
  PRIV-LFS   Git LFS pointer files (real evidence lives in the private data repo)
  PRIV-DATA  data files (.json .csv .svg .geojson .kml .gpx ...) outside the synthetic
             sample house and the schema files
  PRIV-PROV  house-model data whose provenance source is a real capture (tape, scan, photo,
             doc or owner), in any text file outside the sample house and SPEC.md
  PRIV-GEO   latitude/longitude pairs
  PRIV-ADDR  street addresses, or a state code followed by a ZIP code
  PRIV-DENY  any string from the private denylist (address, names, town, ...)
  PRIV-PRINT any number from the private fingerprint list (precise values of the real model,
             such as 29.37), matched only as a whole numeric token: never inside 129.37,
             29.375 or 29.37.1

The denylist is matched on normalised text (Unicode NFKC, case-folded, whitespace
collapsed) and on word boundaries, and is also checked in binary files, file paths,
commit messages and, with --history, every version of every file in a commit range.

In CI mode (--ci, or automatically on GitHub Actions) findings name only the file and
the code: no line numbers or entry numbers, because public CI logs are public.

Denylist lookup, first found wins:
  --denylist FILE, $IDS_DENYLIST_FILE (an error if it points nowhere),
  $PRIVACY_DENYLIST (newline-separated text, e.g. a CI secret),
  ../interior-design-studio-data/privacy/denylist.txt next to this repo,
  ~/.config/interior-design-studio/denylist.txt
With --require-denylist, finding none is a failure.

Fingerprint lookup (one number per line, `#` comments; built by scripts/make_fingerprints.py),
first found wins:
  --fingerprints FILE, $IDS_FINGERPRINTS_FILE (an error if it points nowhere),
  $PRIVACY_FINGERPRINTS (newline-separated text, e.g. a CI secret),
  ../interior-design-studio-data/privacy/fingerprints.txt next to this repo,
  ~/.config/interior-design-studio/fingerprints.txt
With --require-fingerprints, finding none is a failure. Findings never print the number.

Exceptions: `.privacy-allow` at the repo root lists glob patterns for reviewed files
that may be binary or data files (e.g. viewer icons). It is read from the index when
checking staged files. Patterns must name a directory (no bare '*'). Denylist,
address and coordinate checks still apply to allowed files.

Usage:
  python scripts/privacy_guard.py --staged                  # pre-commit hook
  python scripts/privacy_guard.py --commit-msg FILE         # commit-msg hook
  python scripts/privacy_guard.py --all [--ci] [--require-denylist] [--require-fingerprints]
  python scripts/privacy_guard.py --history BASE..HEAD [--ci] [--require-denylist] [--require-fingerprints]
  python scripts/privacy_guard.py FILE...
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

CAPTURE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".tif", ".tiff", ".bmp", ".raw", ".dng",
    ".pdf", ".usdz", ".usd", ".usda", ".usdc", ".obj", ".ply", ".glb", ".gltf", ".fbx", ".stl", ".dae",
    ".las", ".laz", ".e57", ".pts", ".xyz", ".dxf", ".dwg", ".mp4", ".mov", ".m4v", ".avi",
    ".docx", ".xlsx", ".pptx", ".zip", ".7z", ".tar", ".gz",
}
DATA_EXTENSIONS = {".json", ".csv", ".tsv", ".svg", ".geojson", ".kml", ".kmz", ".gpx", ".xml"}
SIGNATURES = [  # (offset, magic, label)
    (0, b"%PDF", "PDF"), (0, b"\xff\xd8\xff", "JPEG"), (0, b"\x89PNG", "PNG"), (0, b"GIF8", "GIF"),
    (0, b"PK\x03\x04", "ZIP, USDZ or Office"), (0, b"glTF", "glTF"), (0, b"RIFF", "media"),
    (4, b"ftyp", "HEIC or video"),
]

# Synthetic data and examples with provenance are expected only here.
PROVENANCE_OK = ["sample-house/*", "SPEC.md"]
# Data files are expected only here.
DATA_OK = ["sample-house/*", "schema/*.schema.json"]

REAL_PROVENANCE = re.compile(r"""["']?\bsrc["']?\s*[:=]\s*["']?(tape|scan|photo|doc|owner)\b""")
LFS_POINTER = b"version https://git-lfs.github.com/spec"


def _cases(*words: str) -> str:
    return "|".join(v for w in words for v in (w, w.upper()))


_STREET_TYPES = _cases("Drive", "Street", "Avenue", "Road", "Lane", "Court", "Way", "Boulevard", "Place",
                       "Circle", "Terrace", "Parkway", "Trail", "Highway", "Dr", "St", "Ave", "Rd", "Ln", "Ct",
                       "Blvd", "Pl", "Cir", "Ter", "Pkwy", "Trl", "Hwy")
STREET = re.compile(
    r"(?<![\w-])\d{1,6}\s+"
    r"(?:(?:N|S|E|W|NE|NW|SE|SW|North|South|East|West|NORTH|SOUTH|EAST|WEST)\.?\s+)?"
    r"(?:[A-Za-z][A-Za-z'.]*\s+){1,3}"
    rf"(?:{_STREET_TYPES})\b"
)
_STATES = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM "
           "NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY").split()
STATE_ZIP = re.compile(rf"\b(?:{'|'.join(_STATES)}),?\s+\d{{5}}(?:-\d{{4}})?\b")
LAT_LON = re.compile(r"(?<![\d.])-?\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}(?![\d.])")

DATA_REPO_NAME = "interior-design-studio-data"


@dataclass
class Block:
    code: str
    path: str
    detail: str
    terse: str = ""  # what CI mode prints instead of detail

    def line(self, ci: bool = False) -> str:
        return f"BLOCK {self.code}: {self.path}: {self.terse if ci and self.terse else self.detail}"


class GuardError(Exception):
    pass


# --------------------------------------------------------------------------- normalisation

def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).casefold()


def compile_denylist(entries: list[str]) -> list[re.Pattern]:
    out = []
    for e in entries:
        norm = normalise(e).strip()
        if norm:
            body = r"\s+".join(re.escape(part) for part in norm.split(" "))
            out.append(re.compile(rf"(?<![0-9a-z]){body}(?![0-9a-z])"))
    return out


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


def history(root: Path, rng: str) -> tuple[list[tuple[str, bytes]], list[tuple[str, str]]]:
    """Every added or modified file version, and every commit message, in a range."""
    base, _, head = rng.partition("..")
    head = head or "HEAD"
    if not base or set(base) == {"0"}:
        spec = [head]  # new branch: scan all of its history
    else:
        try:
            git("cat-file", "-e", f"{base}^{{commit}}", cwd=root)
            spec = [f"{base}..{head}"]
        except subprocess.CalledProcessError:
            spec = [head]
    shas = git("rev-list", *spec, cwd=root).decode().split()
    files, messages = [], []
    for sha in shas:
        short = sha[:7]
        messages.append((f"commit {short} message", git("log", "-1", "--format=%B", sha, cwd=root).decode("utf-8", "replace")))
        names = git("diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "--diff-filter=AM", "-z", sha,
                    cwd=root).decode().split("\0")
        files.extend((f"{n}@{short}", git("show", f"{sha}:{n}", cwd=root)) for n in names if n)
    return files, messages


def _clean_lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def _load_list(root: Path, explicit: Path | None, *, flag: str, env_file: str, env_text: str,
               filename: str) -> tuple[list[str], str]:
    """Shared lookup for the denylist and the fingerprint list. Returns (entries, where they came from)."""
    candidates: list[tuple[str, str | None]] = []
    if explicit:
        if not explicit.is_file():
            raise GuardError(f"{flag} {explicit} does not exist")
        candidates.append((str(explicit), explicit.read_text(encoding="utf-8")))
    if os.environ.get(env_file):
        p = Path(os.environ[env_file]).expanduser()
        if not p.is_file():
            raise GuardError(f"{env_file} is set but points to a missing file")
        candidates.append((f"${env_file}", p.read_text(encoding="utf-8")))
    if os.environ.get(env_text):
        candidates.append((f"${env_text}", os.environ[env_text]))
    for p in (root.parent / DATA_REPO_NAME / "privacy" / filename,
              Path.home() / ".config" / "interior-design-studio" / filename):
        candidates.append((str(p), p.read_text(encoding="utf-8") if p.is_file() else None))
    for where, text in candidates:
        if text is None:
            continue
        entries = _clean_lines(text)
        if entries:
            return entries, where
    return [], ""


def load_denylist(root: Path, explicit: Path | None) -> tuple[list[str], str]:
    """Return (entries, where they came from)."""
    return _load_list(root, explicit, flag="--denylist", env_file="IDS_DENYLIST_FILE",
                      env_text="PRIVACY_DENYLIST", filename="denylist.txt")


NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
# A whole numeric token: not glued to more digits or dots on the left, and not followed by a digit
# or by ".digit" on the right. So 29.37 is found in "29.37 in." and "is 29.37." but not in 129.37, 29.375, 29.37.1.
TOKEN = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?!\d|\.\d)")


def load_fingerprints(root: Path, explicit: Path | None) -> tuple[dict[str, int], str, int]:
    """Return ({number text: entry number}, where they came from, count of lines ignored as not numbers)."""
    entries, where = _load_list(root, explicit, flag="--fingerprints", env_file="IDS_FINGERPRINTS_FILE",
                                env_text="PRIVACY_FINGERPRINTS", filename="fingerprints.txt")
    prints: dict[str, int] = {}
    ignored = 0
    for e in entries:
        if NUMBER.fullmatch(e):
            prints.setdefault(e.lstrip("-"), len(prints) + 1)
        else:
            ignored += 1
    return prints, where, ignored


def load_allow(root: Path, from_index: bool) -> tuple[list[str], list[str]]:
    """Return (patterns, rejected patterns)."""
    text = ""
    if from_index:
        try:
            text = git("show", ":.privacy-allow", cwd=root).decode("utf-8", "replace")
        except subprocess.CalledProcessError:
            text = ""
    elif (root / ".privacy-allow").is_file():
        text = (root / ".privacy-allow").read_text(encoding="utf-8")
    ok, rejected = [], []
    for ln in text.splitlines():
        pat = ln.strip()
        if not pat or pat.startswith("#"):
            continue
        first = pat.split("/")[0]
        (ok if "/" in pat and not any(ch in first for ch in "*?[") else rejected).append(pat)
    return ok, rejected


# --------------------------------------------------------------------------- checks

def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, pat) for pat in patterns)


def _line_of(lines: list[str], pattern: re.Pattern) -> int:
    return next((n for n, ln in enumerate(lines, 1) if pattern.search(normalise(ln))), 0)


def check_prints(where: str, text: str, prints: dict[str, int]) -> list[Block]:
    """Fingerprint check: one block per line and entry, naming the line and entry number, never the number."""
    blocks: list[Block] = []
    for n, ln in enumerate(text.splitlines(), 1):
        for entry in sorted({prints[m.group()] for m in TOKEN.finditer(ln) if m.group() in prints}):
            blocks.append(Block("PRIV-PRINT", where, f"line {n} contains private fingerprint entry #{entry}",
                                "contains a private fingerprint"))
    return blocks


def check_text(where: str, text: str, deny: list[re.Pattern], prints: dict[str, int] | None = None) -> list[Block]:
    """Denylist, fingerprint, address and coordinate checks on any text (file content or a commit message)."""
    blocks: list[Block] = []
    if prints:
        blocks.extend(check_prints(where, text, prints))
    norm = normalise(text)
    lines = text.splitlines()
    for i, pat in enumerate(deny, start=1):
        if pat.search(norm):
            n = _line_of(lines, pat)
            loc = f"line {n}" if n else "text spanning lines"
            blocks.append(Block("PRIV-DENY", where, f"{loc} matches private denylist entry #{i}",
                                "matches the private denylist"))
    for n, ln in enumerate(lines, 1):
        if STREET.search(ln) or STATE_ZIP.search(ln):
            blocks.append(Block("PRIV-ADDR", where, f"line {n} looks like a street address or state + ZIP",
                                "looks like a street address or state + ZIP"))
        if LAT_LON.search(ln):
            blocks.append(Block("PRIV-GEO", where, f"line {n} looks like latitude/longitude",
                                "looks like latitude/longitude"))
    return blocks


def check_file(path: str, content: bytes, deny: list[re.Pattern], allow: list[str],
               prints: dict[str, int] | None = None) -> list[Block]:
    blocks: list[Block] = []
    plain_path = path.split("@")[0]  # history mode appends @sha
    allowed = matches(plain_path, allow)
    ext = Path(plain_path).suffix.lower()

    if content.startswith(LFS_POINTER):
        blocks.append(Block("PRIV-LFS", path, "Git LFS pointer; evidence belongs in the private data repo"))
    sniffed = next((label for off, magic, label in SIGNATURES if content[off:off + len(magic)] == magic), None)
    if not allowed:
        if ext in CAPTURE_EXTENSIONS:
            blocks.append(Block("PRIV-EXT", path, f"'{ext}' files (photos, scans, documents) are not allowed in the engine repo"))
        elif sniffed:
            blocks.append(Block("PRIV-EXT", path, f"content looks like a {sniffed} file"))
        elif ext in DATA_EXTENSIONS and not matches(plain_path, DATA_OK):
            blocks.append(Block("PRIV-DATA", path, f"'{ext}' data files belong in the private data repo or sample-house/"))
    is_binary = b"\0" in content[:8192] or (sniffed is not None)
    if is_binary and not allowed and ext not in CAPTURE_EXTENSIONS and not sniffed:
        blocks.append(Block("PRIV-BIN", path, "binary file; add it to .privacy-allow only if it holds no house data"))

    for i, pat in enumerate(deny, start=1):
        if pat.search(normalise(plain_path)):
            blocks.append(Block("PRIV-DENY", path, f"file path matches private denylist entry #{i}",
                                "file path matches the private denylist"))

    if is_binary:
        # Still look for private strings in binaries (e.g. PNG text chunks, PDF metadata).
        latin = normalise(content.decode("latin-1"))
        wide = normalise(content.decode("utf-16-le", "ignore"))
        for i, pat in enumerate(deny, start=1):
            if pat.search(latin) or pat.search(wide):
                blocks.append(Block("PRIV-DENY", path, f"binary content matches private denylist entry #{i}",
                                    "matches the private denylist"))
        return blocks

    text = content.decode("utf-8", errors="replace")
    blocks.extend(check_text(path, text, deny, prints))
    if not matches(plain_path, PROVENANCE_OK):
        for n, ln in enumerate(text.splitlines(), 1):
            if REAL_PROVENANCE.search(ln):
                blocks.append(Block("PRIV-PROV", path,
                                    f"line {n} has real-capture provenance; house model data belongs in the private data repo",
                                    "has real-capture provenance; house model data belongs in the private data repo"))
                break
    return blocks


def scan(files: list[tuple[str, bytes]], deny: list[re.Pattern], allow: list[str],
         prints: dict[str, int] | None = None) -> list[Block]:
    out: list[Block] = []
    for path, content in files:
        out.extend(check_file(path, content, deny, allow, prints))
    return out


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Block house data from the public engine repo.")
    parser.add_argument("--staged", action="store_true", help="check staged files (pre-commit)")
    parser.add_argument("--all", action="store_true", help="check every tracked file (CI)")
    parser.add_argument("--history", metavar="BASE..HEAD", help="check every file version and commit message in a range")
    parser.add_argument("--commit-msg", type=Path, metavar="FILE", help="check a commit message file (commit-msg hook)")
    parser.add_argument("files", nargs="*", help="check these files")
    parser.add_argument("--denylist", type=Path, help="denylist file (one private string per line)")
    parser.add_argument("--require-denylist", action="store_true", help="fail when no denylist is found")
    parser.add_argument("--fingerprints", type=Path, help="fingerprint file (one number per line)")
    parser.add_argument("--require-fingerprints", action="store_true", help="fail when no fingerprint list is found")
    parser.add_argument("--ci", action="store_true", help="terse output without line or entry numbers")
    args = parser.parse_args(argv)
    modes = [args.staged, args.all, bool(args.history), bool(args.commit_msg), bool(args.files)]
    if sum(modes) != 1:
        parser.error("use exactly one of --staged, --all, --history, --commit-msg, or a list of files")
    ci = args.ci or os.environ.get("GITHUB_ACTIONS") == "true"

    root = repo_root(Path.cwd())
    try:
        entries, _source = load_denylist(root, args.denylist)
    except GuardError as exc:
        print(f"privacy guard: ERROR {exc}", file=sys.stderr)
        return 2
    if entries:
        print(f"privacy guard: {len(entries)} denylist entries loaded", file=sys.stderr)
    elif args.require_denylist:
        print("privacy guard: ERROR no denylist found and --require-denylist is set "
              "(set the PRIVACY_DENYLIST secret in CI; see SPEC §14)", file=sys.stderr)
        return 1
    else:
        print("privacy guard: WARN no denylist found; only pattern checks ran (see SPEC §14)", file=sys.stderr)
    deny = compile_denylist(entries)

    try:
        prints, _where, ignored = load_fingerprints(root, args.fingerprints)
    except GuardError as exc:
        print(f"privacy guard: ERROR {exc}", file=sys.stderr)
        return 2
    if ignored:
        print(f"privacy guard: WARN {ignored} fingerprint line(s) are not numbers and were ignored", file=sys.stderr)
    if prints:
        print(f"privacy guard: {len(prints)} fingerprints loaded", file=sys.stderr)
    elif args.require_fingerprints:
        print("privacy guard: ERROR no fingerprints found and --require-fingerprints is set "
              "(set the PRIVACY_FINGERPRINTS secret in CI; see SPEC §14)", file=sys.stderr)
        return 1

    allow, rejected = load_allow(root, from_index=args.staged)
    for pat in rejected:
        print(f"privacy guard: WARN ignoring .privacy-allow pattern '{pat}' (too broad; name a directory)", file=sys.stderr)

    if args.commit_msg:
        blocks = check_text("commit message", args.commit_msg.read_text(encoding="utf-8", errors="replace"), deny, prints)
        checked = 1
    elif args.history:
        files, messages = history(root, args.history)
        blocks = scan(files, deny, allow, prints)
        for where, msg in messages:
            blocks.extend(check_text(where, msg, deny, prints))
        checked = len(files) + len(messages)
    else:
        if args.staged:
            files = staged_files(root)
        elif args.all:
            files = tracked_files(root)
        else:
            files = [(str(Path(f)), Path(f).read_bytes()) for f in args.files]
        blocks = scan(files, deny, allow, prints)
        checked = len(files)

    for b in blocks:
        print(b.line(ci))
    print(f"privacy guard: {checked} items checked, {len(blocks)} blocked", file=sys.stderr)
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
