#!/usr/bin/env python3
"""Offline/online relevance evaluator for ui-ux-pro-max search quality gates.

Reconstructed from local unit-test contracts (original upstream script was absent).
"""

import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
FIXTURE_DIR = RUNTIME_DIR / "tests" / "fixtures"

REQUIRED_METRICS = (
    "precisionAt1",
    "precisionAt3",
    "mrrAt3",
    "ndcgAt3",
    "negativeAbstention",
)
REQUIRED_SECTIONS = (
    "schemaVersion",
    "status",
    "approvingMaintainer",
    "units",
    "splitPolicy",
    "runtimeFingerprint",
    "oracleFingerprint",
    "baselineRevision",
    "metrics",
    "sampleMinimums",
    "lockedCases",
    "splits",
)


def precision_at_k(grades, k):
    if k <= 0:
        return 0.0
    hits = sum(1 for grade in grades[:k] if grade > 0)
    return hits / k


def reciprocal_rank(grades, k=3):
    for index, grade in enumerate(grades[:k], start=1):
        if grade > 0:
            return 1.0 / index
    return 0.0


def ndcg_at_k(grades, ideal_grades, k=None):
    if k is None:
        k = len(ideal_grades)
    if k <= 0:
        return 0.0
    dcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(grades[:k]))
    ideal = sorted(ideal_grades, reverse=True)[:k]
    idcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(ideal))
    if idcg == 0:
        return 0.0
    return dcg / idcg


def grades_for_results(results, judgments):
    scored = []
    for row in results:
        best = 0
        for judgment in judgments:
            identity = judgment.get("identity", {})
            if all(row.get(key) == val for key, val in identity.items()):
                best = max(best, judgment.get("grade", 0))
        scored.append(best)
    return scored


def validate_fixture(fixture, domains, stacks):
    errors = []
    cases = fixture.get("cases", [])
    if not (60 <= len(cases) <= 100):
        errors.append(f"fixture must contain 60-100 cases; got {len(cases)}")
    seen = set()
    for case in cases:
        cid = case.get("id")
        if cid in seen:
            errors.append(f"duplicate case id: {cid}")
        seen.add(cid)
        if case.get("mode") == "domain" and case.get("domain") not in domains:
            errors.append(f"unknown domain in {cid}: {case.get('domain')}")
        if case.get("mode") == "stack" and case.get("stack") not in stacks:
            errors.append(f"unknown stack in {cid}: {case.get('stack')}")
        for judgment in case.get("judgments", []):
            if judgment.get("grade") not in (1, 2):
                errors.append(f"case {cid} judgment must use grade 1 or 2")
    return errors


def runtime_fingerprint():
    digest = hashlib.sha256()
    for name in ("core.py", "design_system.py", "reasoning_contract.py"):
        path = RUNTIME_DIR / name
        digest.update(name.encode("utf-8"))
        if path.is_file():
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    if DATA_DIR.is_dir():
        for path in sorted(DATA_DIR.rglob("*")):
            if path.is_file() and path.suffix in (".csv", ".json"):
                digest.update(path.relative_to(DATA_DIR).as_posix().encode("utf-8"))
                digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def oracle_fingerprint(cases_path):
    return hashlib.sha256(Path(cases_path).read_bytes()).hexdigest()


def _is_finite_number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _is_nonneg_int(value):
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def _validate_metric_and_sample_block(block, label, errors):
    metrics = block.get("metrics") if isinstance(block.get("metrics"), dict) else {}
    missing_metrics = [m for m in REQUIRED_METRICS if m not in metrics]
    if missing_metrics:
        errors.append(f"{label} missing metrics: {', '.join(missing_metrics)}")
    for name, spec in metrics.items():
        floor = spec.get("floor") if isinstance(spec, dict) else None
        if not _is_finite_number(floor):
            errors.append(f"{label} metric {name} floor must be finite")
    samples = block.get("sampleMinimums") if isinstance(block.get("sampleMinimums"), dict) else {}
    for name, value in samples.items():
        if not _is_nonneg_int(value):
            errors.append(f"{label} sampleMinimum {name} must be a non-negative integer")


def validate_manifest(manifest, runtime_fp, oracle_fp=None):
    errors = []
    missing = [key for key in REQUIRED_SECTIONS if key not in manifest]
    if missing:
        errors.append(f"missing sections: {', '.join(missing)}")
    _validate_metric_and_sample_block(manifest, "root", errors)
    if manifest.get("runtimeFingerprint") != runtime_fp:
        errors.append("runtimeFingerprint mismatch")
    if oracle_fp is not None and manifest.get("oracleFingerprint") != oracle_fp:
        errors.append("oracleFingerprint mismatch")
    revision = str(manifest.get("baselineRevision", ""))
    if not re.fullmatch(r"[0-9a-f]{7,40}", revision):
        errors.append("invalid baselineRevision")
    splits = manifest.get("splits") if isinstance(manifest.get("splits"), dict) else {}
    for split_name in ("calibration", "held_out"):
        if split_name in splits and isinstance(splits[split_name], dict):
            _validate_metric_and_sample_block(splits[split_name], f"split:{split_name}", errors)
    return errors


def _check_block_thresholds(report, manifest, label, failures):
    metrics = manifest.get("metrics", {})
    actual_metrics = report.get("metrics", {})
    for name, spec in metrics.items():
        floor = spec.get("floor", 0.0)
        tol = spec.get("tolerance", 0.0)
        actual = actual_metrics.get(name, 0.0)
        if actual + tol < floor:
            failures.append(f"{label} metric {name}: {actual} < floor {floor} (tol {tol})")
    samples = manifest.get("sampleMinimums", {})
    actual_samples = report.get("samples", {})
    for name, minimum in samples.items():
        actual = actual_samples.get(name, 0)
        if actual < minimum:
            failures.append(f"{label} sample {name}: {actual} < {minimum}")


def check_thresholds(report, manifest):
    failures = []
    _check_block_thresholds(report, manifest, "overall", failures)
    cases_by_id = {c["id"]: c for c in report.get("cases", [])}
    for case_id, rule in manifest.get("lockedCases", {}).items():
        case = cases_by_id.get(case_id)
        if not case:
            failures.append(f"locked case missing: {case_id}")
            continue
        top = rule.get("withinTop", 1)
        min_grade = rule.get("minimumGrade", 1)
        grades = case.get("grades", [])[:top]
        if not any(g >= min_grade for g in grades):
            failures.append(
                f"locked case {case_id} failed (minGrade={min_grade}, actual={case.get('actual')})"
            )
    for split_name, split_manifest in manifest.get("splits", {}).items():
        split_report = report.get("splits", {}).get(split_name, {})
        _check_block_thresholds(split_report, split_manifest, f"split:{split_name}", failures)
    return failures
