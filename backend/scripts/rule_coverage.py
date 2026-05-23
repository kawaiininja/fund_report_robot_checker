#!/usr/bin/env python3
"""对比 reconciliation_rules.yaml 与代码中已实现的 rule_code。"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "reconciliation_rules.yaml"
SERVICES = ROOT / "app" / "services"


def _collect_yaml_codes() -> dict[str, dict]:
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    return {r["code"]: r for r in data.get("rules", [])}


def _collect_code_codes() -> set[str]:
    codes: set[str] = set()
    pattern = re.compile(r'rule_code\s*=\s*["\']([^"\']+)["\']')
    extra_files = [
        SERVICES / "db_validator.py",
    ]
    scan_paths = list(SERVICES.rglob("*.py")) + extra_files
    for py in scan_paths:
        if "rules_engine.py" in str(py) and py.name == "rules_engine.py":
            # still scan legacy file
            pass
        text = py.read_text(encoding="utf-8", errors="ignore")
        codes.update(pattern.findall(text))
        # @register_rule metadata codes=[...]
        for m in re.finditer(r'codes\s*=\s*\[([^\]]+)\]', text):
            for c in re.findall(r'["\']([A-Z]+-\d+)["\']', m.group(1)):
                codes.add(c)
    return codes


def main() -> int:
    yaml_rules = _collect_yaml_codes()
    impl_codes = _collect_code_codes()
    # normalize DB- prefixed
    yaml_set = set(yaml_rules.keys())
    missing = sorted(yaml_set - impl_codes)
    extra = sorted(impl_codes - yaml_set - {c for c in impl_codes if c.startswith("DB-") or c.startswith("R-") or c == "SYSTEM"})

    print(f"YAML rules: {len(yaml_set)}")
    print(f"Implemented rule_code references: {len(impl_codes)}")
    print(f"Missing from code ({len(missing)}):")
    for c in missing:
        meta = yaml_rules[c]
        print(f"  - {c} [{meta.get('priority')}] {meta.get('name')}")
    if extra:
        print(f"\nExtra in code not in YAML ({len(extra)}):")
        for c in extra[:30]:
            print(f"  - {c}")
    coverage = (len(yaml_set) - len(missing)) / max(len(yaml_set), 1) * 100
    print(f"\nCoverage: {coverage:.1f}%")
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
