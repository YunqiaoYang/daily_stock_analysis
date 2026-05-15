#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Q4.3 — Config drift audit.

Walks the codebase looking for `getattr(config, ...)`, `os.environ.get(...)`,
`os.getenv(...)`, and `config.xyz` access patterns, then cross-checks them
against the keys defined in `.env.example`, `strategies/analysis_config.yaml`
and dataclasses in `src/analysis_config.py`. Reports:

  * read_but_not_defined: keys consumed in code that have no documented
    default / definition.
  * defined_but_not_read: keys present in configuration sources that no
    code reference picks up (potential dead config).
  * coverage_pct: rough share of configuration the code actually uses.

Intentionally heuristic — not a perfect AST parse — but good enough to
catch the drift IMPROVEMENT_PLAN.md Q4.3 calls out.

Usage:
    python scripts/config_audit.py
    python scripts/config_audit.py --json --out /tmp/config_audit.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Set

ROOT = Path(__file__).resolve().parent.parent

CODE_DIRS = ("src", "scripts", "api", "bot", "data_provider", "main.py", "server.py")

# Regex captures keys consumed by code
_RE_GETATTR_CONFIG = re.compile(r"getattr\(\s*[A-Za-z_][A-Za-z0-9_]*config[A-Za-z0-9_]*\s*,\s*['\"]([A-Z_][A-Z0-9_]*)['\"]", re.IGNORECASE)
_RE_OS_ENV = re.compile(r"os\.(?:environ|getenv)(?:\.get)?\(\s*['\"]([A-Z_][A-Z0-9_]*)['\"]")
_RE_CONFIG_ATTR = re.compile(r"\bconfig\.([a-z_][a-z0-9_]*)")
_RE_GET_FROM_CONFIG = re.compile(r"\.config\.get\(\s*['\"]([a-z_][a-z0-9_]*)['\"]")


def _walk_python_files() -> List[Path]:
    out: List[Path] = []
    for entry in CODE_DIRS:
        path = ROOT / entry
        if path.is_file() and path.suffix == ".py":
            out.append(path)
            continue
        if path.is_dir():
            out.extend(path.rglob("*.py"))
    return out


def _collect_read_keys() -> Dict[str, List[Path]]:
    keys: Dict[str, Set[Path]] = defaultdict(set)
    for f in _walk_python_files():
        try:
            text = f.read_text(encoding="utf-8")
        except Exception:
            continue
        for regex in (_RE_GETATTR_CONFIG, _RE_OS_ENV):
            for match in regex.findall(text):
                keys[match].add(f)
        for regex in (_RE_CONFIG_ATTR, _RE_GET_FROM_CONFIG):
            for match in regex.findall(text):
                # skip method names that happen to look like config attrs
                if match in {"get", "items", "keys", "values"}:
                    continue
                keys[match].add(f)
    return {k: sorted(v) for k, v in keys.items()}


def _collect_defined_keys() -> Dict[str, Set[str]]:
    """Returns {key: {source_file_label}} for keys defined in config sources."""
    defined: Dict[str, Set[str]] = defaultdict(set)

    # .env.example
    env_example = ROOT / ".env.example"
    if env_example.exists():
        for line in env_example.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key = line.split("=", 1)[0].strip()
                defined[key].add(".env.example")

    # strategies/analysis_config.yaml — flatten top-level keys
    yaml_path = ROOT / "strategies" / "analysis_config.yaml"
    if yaml_path.exists():
        try:
            import yaml
            data = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}

            def _walk(prefix: str, node):
                if isinstance(node, dict):
                    for k, v in node.items():
                        new_prefix = f"{prefix}.{k}" if prefix else k
                        defined[k].add("analysis_config.yaml")
                        _walk(new_prefix, v)

            _walk("", data)
        except Exception:
            pass

    # src/analysis_config.py — dataclass field names (heuristic)
    cfg_py = ROOT / "src" / "analysis_config.py"
    if cfg_py.exists():
        text = cfg_py.read_text(encoding="utf-8")
        # Capture lines like `name: type = default` inside @dataclass blocks
        for line in text.splitlines():
            m = re.match(r"\s*([a-z_][a-z0-9_]*)\s*:\s*[A-Za-z_\[\]\.,'\" |]+\s*=", line)
            if m:
                defined[m.group(1)].add("src/analysis_config.py")

    return defined


def main() -> int:
    parser = argparse.ArgumentParser(description="Q4.3 — config drift audit")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    read_keys = _collect_read_keys()
    defined_keys = _collect_defined_keys()

    read_set = set(read_keys.keys())
    defined_set = set(defined_keys.keys())

    # Match case-insensitively because env vars are UPPER, dataclass attrs are lower
    norm_defined = {k.lower(): k for k in defined_set}
    norm_read = {k.lower(): k for k in read_set}

    read_but_not_defined = sorted(
        k for k in read_set
        if k.lower() not in norm_defined and not k.startswith("_")
    )
    defined_but_not_read = sorted(
        k for k in defined_set
        if k.lower() not in norm_read
    )
    matched = sorted(set(norm_read.keys()) & set(norm_defined.keys()))

    coverage_pct = round(len(matched) / max(len(defined_set), 1) * 100, 1)

    report = {
        "total_read_keys": len(read_set),
        "total_defined_keys": len(defined_set),
        "matched_keys": len(matched),
        "coverage_pct": coverage_pct,
        "read_but_not_defined": read_but_not_defined,
        "defined_but_not_read": defined_but_not_read,
        "matched_sample": matched[:20],
    }

    if args.json or args.out:
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        if args.json:
            print(text)
    else:
        print("=" * 64)
        print("Config Drift Audit")
        print("=" * 64)
        print(f"  read keys (code):    {len(read_set)}")
        print(f"  defined keys (cfg):  {len(defined_set)}")
        print(f"  matched (case-ins.): {len(matched)}  ({coverage_pct}% coverage of defined)")
        print(f"\n  read_but_not_defined ({len(read_but_not_defined)}):")
        for k in read_but_not_defined[:30]:
            sample = read_keys.get(k, [])
            if sample:
                rel = sample[0].relative_to(ROOT)
                print(f"    - {k}  (e.g. {rel})")
            else:
                print(f"    - {k}")
        if len(read_but_not_defined) > 30:
            print(f"    ... and {len(read_but_not_defined) - 30} more")
        print(f"\n  defined_but_not_read ({len(defined_but_not_read)}):")
        for k in defined_but_not_read[:30]:
            sources = defined_keys.get(k, set())
            print(f"    - {k}  (from: {','.join(sorted(sources))})")
        if len(defined_but_not_read) > 30:
            print(f"    ... and {len(defined_but_not_read) - 30} more")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
