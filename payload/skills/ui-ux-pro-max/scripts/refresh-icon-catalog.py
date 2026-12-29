#!/usr/bin/env python3
"""Deterministic Phosphor icon catalog refresh script.

Reconstructed from local unit-test contracts (original upstream script was absent).
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

WEIGHTS = ["thin", "light", "regular", "bold", "fill", "duotone"]


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--package-json", type=Path, required=True)
    parser.add_argument("--react-package-json", type=Path, required=True)
    parser.add_argument("--react-exports-input", type=Path, required=True)
    parser.add_argument("--curated-csv", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verified-at", required=True)
    parser.add_argument("--expected-count", type=int)
    args = parser.parse_args()

    core_pkg = json.loads(args.package_json.read_text(encoding="utf-8"))
    if core_pkg.get("version") != "2.1.1":
        fail(f"core package version must be 2.1.1; got {core_pkg.get('version')}")
    react_pkg = json.loads(args.react_package_json.read_text(encoding="utf-8"))
    react_exports = json.loads(args.react_exports_input.read_text(encoding="utf-8"))
    client_exports = set(react_exports.get("client", []))
    ssr_exports = set(react_exports.get("ssr", []))

    raw_icons = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(raw_icons, list):
        fail("invalid official IconEntry schema: expected list")
    if args.expected_count is not None and len(raw_icons) != args.expected_count:
        fail(f"expected {args.expected_count} icons; got {len(raw_icons)}")

    required_keys = ("name", "pascal_name", "codepoint", "categories")
    seen_names = set()
    by_name = {}
    normalized = []

    for entry in raw_icons:
        if not isinstance(entry, dict) or not all(k in entry for k in required_keys):
            fail("invalid official IconEntry schema")
        name = entry["name"]
        comp = entry["pascal_name"]
        if name in seen_names:
            fail(f"alias collides with icon name: {name}")
        seen_names.add(name)
        if comp not in client_exports or comp not in ssr_exports:
            fail(f"React exports missing component {comp}")
        alias = entry.get("alias")
        if isinstance(alias, dict) and alias.get("name"):
            aname = alias["name"]
            if aname in seen_names:
                fail(f"alias collides with existing name: {aname}")
            seen_names.add(aname)
        cats = list(dict.fromkeys(entry.get("categories", [])))
        item = {
            "name": name,
            "component": comp,
            "categories": cats,
            "clientImport": f'import {{ {comp} }} from "@phosphor-icons/react"',
            "ssrImport": f'import {{ {comp} }} from "@phosphor-icons/react/ssr"',
        }
        by_name[name] = comp
        normalized.append(item)

    normalized.sort(key=lambda x: x["name"])

    curated_count = 0
    with args.curated_csv.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("Library") != "Phosphor":
                continue
            curated_count += 1
            icon_name = row.get("Icon Name", "")
            match = re.search(r"import\s*\{\s*([A-Za-z0-9]+)\s*\}", row.get("Import Code", ""))
            comp = match.group(1) if match else ""
            if by_name.get(icon_name) != comp:
                fail(f"curated import component does not match for {icon_name}: {comp}")

    manifest = {
        "schemaVersion": 1,
        "status": "active",
        "verifiedAt": args.verified_at,
        "source": {
            "package": core_pkg.get("name", "@phosphor-icons/core"),
            "version": core_pkg.get("version"),
            "reactPackage": react_pkg.get("name", "@phosphor-icons/react"),
            "reactVersion": react_pkg.get("version"),
        },
        "reactImports": {
            "clientModule": "@phosphor-icons/react",
            "ssrModule": "@phosphor-icons/react/ssr",
        },
        "weights": WEIGHTS,
        "iconCount": len(normalized),
        "curatedValidatedCount": curated_count,
        "icons": normalized,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
