#!/usr/bin/env python3
"""Deterministic Google Fonts catalog refresh script.

Reconstructed from local unit-test contracts (original upstream script was absent).
"""

import argparse
import csv
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

VALID_LICENSES = {"OFL", "APACHE2", "UFL"}
CSV_HEADERS = [
    "Family", "Category", "Stroke", "Classifications", "Keywords", "Styles",
    "Variable Axes", "Subsets", "Designers", "Popularity Rank", "Trending Rank",
    "Is Noto", "Date Added", "Last Modified", "Google Fonts URL",
]


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(2)


def _valid_date(value):
    try:
        parsed = date.fromisoformat(value)
        return parsed.year > 1970
    except (TypeError, ValueError):
        return False


def _valid_exclusion_source(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
        if parsed.username or parsed.password or parsed.port:
            return False
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    if parsed.hostname == "fonts.google.com":
        return bool(parsed.path)
    return parsed.hostname == "github.com" and (
        parsed.path == "/google/fonts" or parsed.path.startswith("/google/fonts/")
    )


def _variant_to_style(variant):
    if variant == "regular":
        return "400"
    if variant == "italic":
        return "400i"
    if variant.endswith("italic"):
        return variant[:-6] + "i"
    return variant


def _load_metadata_root(root_path, expected_names):
    root = Path(root_path)
    families = {}
    for pb in sorted(root.rglob("METADATA.pb")):
        text = pb.read_text(encoding="utf-8", errors="ignore")
        name = re.search(r'(?m)^name:\s*"([^"]+)"', text)
        lic = re.search(r'(?m)^license:\s*"([^"]+)"', text)
        added = re.search(r'(?m)^date_added:\s*"([^"]+)"', text)
        designers = re.findall(r'(?m)^designer:\s*"([^"]+)"', text)
        if name and lic and name.group(1) in expected_names:
            families[name.group(1)] = {
                "name": name.group(1),
                "designer": designers if len(designers) > 1 else (designers[0] if designers else ""),
                "license": lic.group(1),
                "date_added": added.group(1) if added else "",
            }
    if expected_names and len(families) < 0.9 * len(expected_names):
        fail(f"matched fewer than 90% of families from --metadata-root ({len(families)}/{len(expected_names)})")
    return {"families": list(families.values()), "excludedFamilies": []}


def _parse_api_items(path, expected_count):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("kind") != "webfonts#webfontList":
        fail("expected Google Fonts API kind 'webfonts#webfontList'")
    items = data.get("items")
    if not isinstance(items, list) or (expected_count is not None and len(items) != expected_count):
        fail(f"expected {expected_count} items in API input")
    records = {}
    for item in items:
        family = item["family"]
        for url in item.get("files", {}).values():
            if not str(url).startswith("https://fonts.gstatic.com/"):
                fail(f"unexpected font file URL (must start with https://fonts.gstatic.com): {url}")
        last_mod = item.get("lastModified", "")
        if not _valid_date(last_mod):
            fail(f"suspicious date for {family}: {last_mod}")
        styles = sorted({_variant_to_style(v) for v in item.get("variants", [])})
        axes = [f"{a['tag']}: {a['start']}..{a['end']}" for a in item.get("axes", [])]
        subsets = sorted({s for s in item.get("subsets", []) if s != "menu"})
        cat = item.get("category", "").replace("-", " ").title()
        records[family] = {
            "Family": family,
            "Category": cat,
            "Stroke": "",
            "Classifications": "",
            "Styles": " | ".join(styles),
            "Variable Axes": " | ".join(axes),
            "Subsets": " | ".join(subsets),
            "Designers": "",
            "Popularity Rank": "",
            "Trending Rank": "",
            "Is Noto": "Yes" if family.startswith("Noto ") else "No",
            "Date Added": "",
            "Last Modified": last_mod,
        }
    return records


def _parse_catalog_items(path, expected_count):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data.get("familyMetadataList")
    if not isinstance(items, list) or (expected_count is not None and len(items) != expected_count):
        fail(f"expected {expected_count} items in catalog input")
    records = {}
    for item in items:
        family = item["family"]
        popularity = item.get("popularity")
        if isinstance(popularity, bool) or not isinstance(popularity, int) or popularity < 0:
            fail(f"invalid popularity for {family}: {popularity!r}")
        axes_raw = item.get("axes", [])
        tags = [a["tag"] for a in axes_raw]
        if len(tags) != len(set(tags)):
            fail(f"duplicate axis tags for {family}: {tags}")
        last_mod = item.get("lastModified", "")
        date_added = item.get("dateAdded", "")
        if not _valid_date(last_mod) or (date_added and not _valid_date(date_added)):
            fail(f"suspicious date for {family}: {last_mod}")
        axes = [
            f"{a['tag']}: {int(a['min']) if float(a['min']).is_integer() else a['min']}.."
            f"{int(a['max']) if float(a['max']).is_integer() else a['max']}"
            for a in axes_raw
        ]
        subsets = sorted({s for s in item.get("subsets", []) if s != "menu"})
        styles = sorted(item.get("fonts", {}).keys())
        records[family] = {
            "Family": family,
            "Category": item.get("category", ""),
            "Stroke": item.get("stroke", ""),
            "Classifications": " | ".join(item.get("classifications", [])),
            "Styles": " | ".join(styles),
            "Variable Axes": " | ".join(axes),
            "Subsets": " | ".join(subsets),
            "Designers": " | ".join(item.get("designers", [])),
            "Popularity Rank": str(popularity),
            "Trending Rank": str(item.get("trending", "")),
            "Is Noto": "Yes" if item.get("isNoto") else "No",
            "Date Added": date_added,
            "Last Modified": last_mod,
        }
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--api-input", type=Path)
    parser.add_argument("--catalog-input", type=Path)
    parser.add_argument("--metadata-input", type=Path)
    parser.add_argument("--metadata-root", type=Path)
    parser.add_argument("--existing-csv", type=Path)
    parser.add_argument("--overrides", type=Path)
    parser.add_argument("--output-csv", type=Path, required=True)
    parser.add_argument("--license-output", type=Path, required=True)
    parser.add_argument("--verified-at", required=True)
    parser.add_argument("--metadata-revision", required=True)
    parser.add_argument("--expected-count", type=int)
    parser.add_argument("--approve-changes", action="store_true")
    args = parser.parse_args()

    if args.live and not os.environ.get("GOOGLE_FONTS_API_KEY"):
        fail("GOOGLE_FONTS_API_KEY is required for --live; use --api-input for offline CI")

    out_dir = args.output_csv.parent
    if (out_dir / ".google-font-refresh.lock").exists():
        fail("another refresh is already running (.google-font-refresh.lock present)")
    if (out_dir / ".google-font-refresh.incomplete.json").exists():
        fail("incomplete prior refresh (.google-font-refresh.incomplete.json present)")

    if args.api_input:
        records = _parse_api_items(args.api_input, args.expected_count)
    elif args.catalog_input:
        records = _parse_catalog_items(args.catalog_input, args.expected_count)
    else:
        fail("provide --api-input or --catalog-input")

    if args.metadata_root:
        metadata = _load_metadata_root(args.metadata_root, set(records))
    elif args.metadata_input:
        metadata = json.loads(args.metadata_input.read_text(encoding="utf-8"))
    else:
        fail("provide --metadata-input or --metadata-root")

    existing_rows = {}
    if args.existing_csv and args.existing_csv.is_file():
        with args.existing_csv.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                existing_rows[row["Family"]] = row

    overrides = {}
    if args.overrides and args.overrides.is_file():
        overrides = json.loads(args.overrides.read_text(encoding="utf-8")).get("families", {})
        unknown = sorted(set(overrides) - set(records))
        if unknown:
            fail(f"overrides target unknown families: {', '.join(unknown)}")

    excluded_out = []
    excluded_names = set()
    for item in metadata.get("excludedFamilies", []):
        name = item.get("name", "")
        source = item.get("source", "")
        if not name or not _valid_exclusion_source(source):
            fail(f"invalid exclusion source for {name}: {source}")
        excluded_names.add(name)
        excluded_out.append({
            "name": name,
            "reason": item.get("reason", ""),
            "source": source,
            "status": "needs-review",
            "verifiedAt": args.verified_at,
        })

    licensed_map = {}
    for item in metadata.get("families", []):
        name = item.get("name", "")
        lic = item.get("license", "")
        if lic not in VALID_LICENSES:
            fail(f"invalid or missing official license for {name}: {lic}")
        licensed_map[name] = item

    active_names = sorted(name for name in records if name not in excluded_names)
    if existing_rows and set(active_names) != set(existing_rows) and not args.approve_changes:
        added = sorted(set(active_names) - set(existing_rows))
        removed = sorted(set(existing_rows) - set(active_names))
        print(json.dumps({"added": added, "removed": removed}))
        fail("family-set changes require --approve-changes")

    out_rows = []
    license_families = []
    for name in active_names:
        if name not in licensed_map:
            fail(f"invalid or missing official license for {name}")
        rec = dict(records[name])
        prev = existing_rows.get(name, {})
        meta = licensed_map[name]
        for field in ("Stroke", "Classifications", "Keywords", "Date Added"):
            if not rec.get(field) and prev.get(field):
                rec[field] = prev[field]
        if not rec.get("Date Added") and meta.get("date_added"):
            rec["Date Added"] = meta["date_added"]
        if not rec.get("Designers"):
            designer = meta.get("designer", "")
            rec["Designers"] = " | ".join(designer) if isinstance(designer, list) else str(designer)
        for field, val in overrides.get(name, {}).items():
            rec[field] = val
        rec["Google Fonts URL"] = f"https://fonts.google.com/specimen/{quote_plus(name)}"
        out_rows.append({h: rec.get(h, "") for h in CSV_HEADERS})
        license_families.append({
            "name": name,
            "designer": meta.get("designer", ""),
            "license": meta["license"],
            "date_added": meta.get("date_added") or rec.get("Date Added", ""),
            "status": "active",
            "verifiedAt": args.verified_at,
        })

    out_dir.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_HEADERS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(out_rows)

    license_payload = {
        "schemaVersion": 1,
        "source": {
            "repository": "https://github.com/google/fonts",
            "metadataFile": "METADATA.pb",
            "revision": args.metadata_revision,
        },
        "familyCount": len(license_families),
        "families": license_families,
        "excludedFamilies": excluded_out,
    }
    args.license_output.parent.mkdir(parents=True, exist_ok=True)
    args.license_output.write_text(json.dumps(license_payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"familyCount": len(out_rows), "excludedFamilies": excluded_out}))


if __name__ == "__main__":
    main()
