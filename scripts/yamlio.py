"""One place to read YAML: libyaml's C loader when this PyYAML has it, the pure-Python loader otherwise.

`load(Path)` reads and parses a file (UTF-8). `load(str)` parses the text itself.
Both loaders give the same result, dates included (tests/unit/test_yamlio.py compares them on the
sample house). Errors are `yaml.YAMLError` either way.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def load(source: Path | str, loader: type | None = None) -> Any:
    text = source.read_text(encoding="utf-8") if isinstance(source, Path) else source
    return yaml.load(text, Loader=loader or Loader)
