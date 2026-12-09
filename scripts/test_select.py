#!/usr/bin/env python3
"""Pick the tests that a change needs (SPEC §11.2).

tests/impact.yaml maps each source file (scripts/*.py, rules/*.yaml, schema/*.json, SPEC.md, agents/*,
and a few test helpers) to the test files that exercise it. This script reads the files changed against
a base and prints (or runs) the pytest arguments for them.

Selection:
  - a changed test file always runs, with every test file that imports it;
  - a changed source file selects its mapped test files;
  - tests/conftest.py, pytest.ini, requirements*.txt, .github/ and sample-house/ select the full suite;
  - a script, rule, schema or agent file missing from the map selects the full suite and warns that the map needs a rebuild;
  - anything else (docs, README, SKILL.md, ...) selects nothing.

Levels:
  commit   the selected tests (default)
  round    the selected tests plus tests/golden and the default naming fuzz

Changed files = files that differ from the base (default: the merge-base with the branch's upstream,
or with origin/main) plus uncommitted and untracked files. `--base HEAD` means "this commit only".

Usage:
  python scripts/test_select.py [--level commit|round] [--base REF] [--run]
  python scripts/test_select.py --rebuild     # regenerate tests/impact.yaml from coverage contexts

--rebuild runs the default suite once with `--cov-context=test`, maps each script to the test files
whose tests executed it, then adds what coverage can't see: tests that import or name a script (the
session memo of scan_mesh.register in conftest.py and subprocess runs hide those), scripts that import
it, rules and schema files to their consumers, SPEC.md to the registry test, agents to the contract
test. Rebuild at the end of each phase and whenever a script or a test file is added.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yamlio

ROOT = Path(__file__).resolve().parent.parent
MAP_PATH = ROOT / "tests" / "impact.yaml"

FULL_SUITE = ["tests/conftest.py", "*/conftest.py", "pytest.ini", ".coveragerc", "requirements*.txt", ".github/*", "sample-house/*"]
UNMAPPED_FULL = ["rules/*.yaml", "schema/*.json", "agents/*.md"]  # a new file here has no consumers yet
ROUND_EXTRAS = ["tests/golden", "tests/unit/test_names_fuzz.py"]
STATIC_SPEC_TEST = "tests/golden/test_registry.py"
STATIC_AGENT_TEST = "tests/unit/test_agent_contracts.py"
STATIC_GUARD_TESTS = {"scripts/privacy_guard.py": ["tests/golden/test_gt08_privacy.py", "tests/unit/test_privacy_guard.py"]}
HEADER = """# Which test files exercise each source file (SPEC §11.2). Generated: python scripts/test_select.py --rebuild
# Do not edit by hand. Rebuild at the end of each phase and whenever a script or a test file is added.
"""


@dataclass
class Plan:
    full: bool = False
    tests: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def pytest_args(self, level: str = "commit", xdist: bool = False) -> list[str]:
        if self.full:
            paths = ["tests"]
        else:
            paths = set(self.tests)
            if level == "round":
                paths = {p for p in paths if not p.startswith("tests/golden/")} | set(ROUND_EXTRAS)
            paths = sorted(paths)
        if not paths:
            return []
        return ["-q", *(["-n", "auto"] if xdist else []), *paths]


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def select(changed: list[str], mapping: dict[str, list[str]], existing_tests: set[str]) -> Plan:
    """The plan for a list of changed paths (repo-relative, '/' separated).
    `mapping` is the impact map; `existing_tests` the test files that exist now."""
    plan = Plan()
    for path in sorted(set(changed)):
        name = Path(path).name
        if _matches(path, FULL_SUITE):
            plan.full = True
            plan.reasons.append(f"{path}: full suite")
        elif path.startswith("tests/") and name.startswith("test_") and name.endswith(".py"):
            if path in existing_tests:  # a changed test runs, and so does every test file that imports it
                importers = [x for x in mapping.get(path, []) if x in existing_tests]
                plan.tests.update([path, *importers])
                plan.reasons.append(f"{path}: changed test" + (f" and {len(importers)} importer(s)" if importers else ""))
        elif path in mapping:
            hit = [t for t in mapping[path] if t in existing_tests]
            plan.tests.update(hit)
            plan.reasons.append(f"{path}: {len(hit)} test file(s)")
        elif _matches(path, UNMAPPED_FULL):
            plan.full = True
            plan.warnings.append(f"{path} is not in tests/impact.yaml: running the full suite. "
                                 "Rebuild the map: python scripts/test_select.py --rebuild")
            plan.reasons.append(f"{path}: unmapped rules, schema or agent file, full suite")
        elif path.startswith("scripts/") and path.endswith(".py") and "/" not in path[len("scripts/"):]:
            plan.full = True
            plan.warnings.append(f"{path} is not in tests/impact.yaml: running the full suite. "
                                 "Rebuild the map: python scripts/test_select.py --rebuild")
            plan.reasons.append(f"{path}: unmapped script, full suite")
    return plan


# --------------------------------------------------------------------------- git

def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def _ok(*args: str) -> str | None:
    try:
        return git(*args).strip() or None
    except subprocess.CalledProcessError:
        return None


def resolve_base(base: str | None) -> tuple[str | None, str]:
    """(commit to diff against, how it was chosen). None means no base could be found."""
    candidates = [base] if base else ["@{upstream}", "origin/main"]
    for ref in candidates:
        mb = _ok("merge-base", "HEAD", ref)
        if mb:
            return mb, ref
    return None, ""


def changed_files(base: str | None) -> tuple[list[str] | None, str]:
    """Files changed against the base plus uncommitted and untracked files; None when there is no base."""
    commit, how = resolve_base(base)
    if commit is None:
        return None, ""
    names = git("diff", "--name-only", "--no-renames", "-z", commit).split("\0")
    names += git("ls-files", "--others", "--exclude-standard", "-z").split("\0")
    return sorted({n for n in names if n}), how


# --------------------------------------------------------------------------- map

def load_map(path: Path = MAP_PATH) -> dict[str, list[str]]:
    data = yamlio.load(path) or {}
    return {k: list(v) for k, v in (data.get("map") or {}).items()}


def all_test_files() -> set[str]:
    return {p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("test_*.py")}


def module_imports(text: str, modules: set[str]) -> set[str]:
    found: set[str] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return found
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found & modules


def names_script(text: str, module: str) -> bool:
    return f"{module}.py" in text or module in module_imports(text, {module})


def static_map(root: Path, tests: set[str], coverage_map: dict[str, set[str]]) -> dict[str, set[str]]:
    """Combine what coverage saw with what it can't see. All paths are repo-relative."""
    scripts = sorted(p.relative_to(root).as_posix() for p in (root / "scripts").glob("*.py"))
    modules = {Path(s).stem: s for s in scripts}
    script_text = {s: (root / s).read_text(encoding="utf-8") for s in scripts}
    # every python file under tests/ except conftest: the test files and the helpers they import
    units = sorted(p.relative_to(root).as_posix() for p in (root / "tests").rglob("*.py") if p.name != "conftest.py")
    unit_text = {u: (root / u).read_text(encoding="utf-8") for u in units}
    test_text = {t: unit_text[t] for t in tests if t in unit_text}
    unit_of = {Path(u).stem: u for u in units}
    unit_importers: dict[str, set[str]] = {u: set() for u in units}
    for u, text in unit_text.items():
        for m in module_imports(text, set(unit_of)):
            if unit_of[m] != u:
                unit_importers[unit_of[m]].add(u)

    def with_importers(seeds: set[str], through_tests: bool = False) -> set[str]:
        """The test files among the seeds, and every file that imports a seed or a helper, directly or not.
        Importers of a *test* file are followed only when `through_tests` (a changed test selects the tests that import
        it). A changed script doesn't select them: a test that imports `place` from another test file runs the
        script's code through it, and coverage contexts already record that."""
        seen, todo = set(seeds), list(seeds)
        while todo:
            cur = todo.pop()
            if cur in tests and not through_tests:
                continue
            for imp in unit_importers.get(cur, ()):
                if imp not in seen:
                    seen.add(imp)
                    todo.append(imp)
        return seen & tests

    direct: dict[str, set[str]] = {s: set(coverage_map.get(s, ())) for s in scripts}
    for s, mod in ((s, Path(s).stem) for s in scripts):
        direct[s].update(u for u, text in unit_text.items() if names_script(text, mod))
    for s, extra in STATIC_GUARD_TESTS.items():  # privacy_guard runs as a subprocess, which contexts can't attribute
        if s in direct:
            direct[s].update(t for t in extra if t in tests)

    importers: dict[str, set[str]] = {s: set() for s in scripts}
    for s, text in script_text.items():
        for m in module_imports(text, set(modules)):
            if modules[m] != s:
                importers[modules[m]].add(s)

    result: dict[str, set[str]] = {}
    for s in scripts:  # tests of a script, and of every script that imports it, directly or not
        seen, todo = {s}, [s]
        while todo:
            for imp in importers[todo.pop()]:
                if imp not in seen:
                    seen.add(imp)
                    todo.append(imp)
        result[s] = with_importers(set().union(*(direct[x] for x in seen)))

    def consumers(files: list[Path], dir_words: list[str]) -> None:
        for f in files:
            rel = f.relative_to(root).as_posix()
            out = with_importers({u for u, text in unit_text.items() if f.name in text})
            for s, text in script_text.items():
                if f.name in text or any(w in text for w in dir_words):
                    out |= result[s]
            result[rel] = out

    consumers(sorted((root / "rules").glob("*.yaml")), ['"rules"', "rules/", "rules_dir"])
    consumers(sorted((root / "schema").rglob("*.json")), ["SCHEMA_DIR", '"schema"', "schema/"])
    for f in sorted((root / "schema").rglob("*.json")):  # agent contracts read every schema
        result[f.relative_to(root).as_posix()] |= {STATIC_AGENT_TEST} & tests
    result["SPEC.md"] = ({STATIC_SPEC_TEST} & tests) | with_importers({u for u, text in unit_text.items() if "SPEC.md" in text})
    for f in sorted((root / "agents").glob("*.md")):
        result[f"agents/{f.name}"] = ({STATIC_AGENT_TEST} & tests) | {t for t, text in test_text.items() if f.name in text}
    for f in sorted((root / ".githooks").glob("*")):
        result[f".githooks/{f.name}"] = {t for t, text in test_text.items() if f.name in text}
    for u in units:  # a changed test or helper selects the test files that import it
        result[u] = with_importers(unit_importers[u], through_tests=True) - {u}
    # non-code files that tests read by name (THIRD_PARTY_NOTICES.md, docs, ...): a quoted file name or path on a line
    # that reads a repo file (read_text, read_bytes, open, or a path under ROOT). Names that only appear as test data
    # (a changed-file list in a test of this script) don't count.
    readers = ("read_text", "read_bytes", "open(", "ROOT")
    read_lines = {u: [ln for ln in text.splitlines() if any(r in ln for r in readers)] for u, text in unit_text.items()}
    skip_dirs = {".git", "sample-house", "__pycache__", "node_modules", ".pytest_cache"}
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        if not f.is_file() or f.suffix == ".py" or skip_dirs & set(rel.parts) or rel.parts[0] == "tests" and f.suffix != ".yaml":
            continue
        quoted = re.compile(r"""["'](?:[^"'\n]*/)?""" + re.escape(f.name) + r"""["']""")
        found = with_importers({u for u, lines in read_lines.items() if any(quoted.search(ln) for ln in lines)})
        if found:
            result.setdefault(rel.as_posix(), set()).update(found)
    if ".privacy-allow" in {p.name for p in root.iterdir()}:  # the guard reads it when GT-08 scans the whole repo
        result.setdefault(".privacy-allow", set()).update(t for t in STATIC_GUARD_TESTS["scripts/privacy_guard.py"] if t in tests)
    result["tests/impact.yaml"] = {t for t in tests if t.endswith("test_test_select.py")}
    return {k: v for k, v in result.items() if v}


def coverage_contexts(root: Path) -> dict[str, set[str]]:
    """Run the default suite once with test contexts; return script -> test files that executed it."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "COVERAGE_FILE": str(Path(tmp) / ".coverage")}
        env.pop("COV_CORE_SOURCE", None)
        pytest_args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--cov=scripts",
                       "--cov-config=.coveragerc", "--cov-context=test", "--cov-report="]
        try:
            import xdist  # noqa: F401
            pytest_args += ["-n", "auto"]
        except ImportError:
            pass
        run = subprocess.run(pytest_args, cwd=root, env=env)
        if run.returncode not in (0, 1):  # 1 = some test failed; the map-is-current test fails until this rebuild is done
            raise SystemExit(f"test_select: pytest stopped (exit {run.returncode}); fix that before rebuilding the map")
        if run.returncode == 1:
            print("test_select: WARN some tests failed during the rebuild; check them after the map is written", file=sys.stderr)
        out = Path(tmp) / "cov.json"
        subprocess.run([sys.executable, "-m", "coverage", "json", "--show-contexts", "--rcfile=.coveragerc",
                        "-o", str(out)], cwd=root, env=env, check=True, capture_output=True)
        files = json.loads(out.read_text())["files"]
    result: dict[str, set[str]] = {}
    for path, info in files.items():
        p = Path(path)
        rel = p.relative_to(root).as_posix() if p.is_absolute() else p.as_posix()
        if not (rel.startswith("scripts/") and rel.endswith(".py")):
            continue
        tests = {c.split("|")[0].split("::")[0] for ctxs in info.get("contexts", {}).values() for c in ctxs if c}
        result[rel] = {t for t in tests if t.startswith("tests/")}
    return result


def write_map(mapping: dict[str, set[str]], path: Path) -> None:
    lines = [HEADER, "map:\n"]
    for key in sorted(mapping):
        lines.append(f"  {key}:\n" + "".join(f"    - {t}\n" for t in sorted(mapping[key])))
    path.write_text("".join(lines), encoding="utf-8")


def rebuild(root: Path = ROOT, path: Path = MAP_PATH) -> int:
    mapping = static_map(root, {p.relative_to(root).as_posix() for p in (root / "tests").rglob("test_*.py")},
                         coverage_contexts(root))
    write_map(mapping, path)
    print(f"test_select: wrote {path.relative_to(root) if path.is_relative_to(root) else path}: "
          f"{len(mapping)} source files -> {len({t for v in mapping.values() for t in v})} test files")
    return 0


# --------------------------------------------------------------------------- CLI

def have_xdist() -> bool:
    try:
        import xdist  # noqa: F401
        return True
    except ImportError:
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Select the tests a change needs (SPEC §11.2).")
    ap.add_argument("--level", choices=["commit", "round"], default="commit")
    ap.add_argument("--base", help="diff against the merge-base with this ref (default: upstream, else origin/main)")
    ap.add_argument("--run", action="store_true", help="run pytest instead of printing its arguments")
    ap.add_argument("--rebuild", action="store_true", help="regenerate tests/impact.yaml from coverage contexts")
    ap.add_argument("--map", type=Path, default=MAP_PATH, help="the impact map (default tests/impact.yaml)")
    args = ap.parse_args(argv)
    if args.rebuild:
        return rebuild(ROOT, args.map)

    changed, how = changed_files(args.base)
    if changed is None:
        print("test_select: WARN no base found (no upstream, no origin/main); running the full suite", file=sys.stderr)
        plan = Plan(full=True)
    else:
        if not args.map.is_file():
            print(f"test_select: WARN {args.map} is missing; running the full suite. Run --rebuild", file=sys.stderr)
            plan = Plan(full=True)
        else:
            plan = select(changed, load_map(args.map), all_test_files())
        print(f"test_select: {len(changed)} changed file(s) against {how}", file=sys.stderr)
    for w in plan.warnings:
        print(f"test_select: WARN {w}", file=sys.stderr)
    for r in plan.reasons:
        print(f"test_select:   {r}", file=sys.stderr)

    pytest_args = plan.pytest_args(args.level, xdist=have_xdist())
    if not pytest_args:
        print("test_select: no tests selected", file=sys.stderr)
        return 0
    if not args.run:
        print(shlex.join(pytest_args))
        return 0
    print(f"test_select: pytest {shlex.join(pytest_args)}", file=sys.stderr)
    rc = subprocess.run([sys.executable, "-m", "pytest", *pytest_args], cwd=ROOT).returncode
    return 0 if rc == 5 else rc  # 5 = nothing collected (e.g. a file whose tests are all slow)


if __name__ == "__main__":
    sys.exit(main())
