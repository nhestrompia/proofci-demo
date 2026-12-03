#!/usr/bin/env python3
import json
import os
import re
import sys
from pathlib import Path

root = Path(os.environ.get("BENCH_ROOT", "."))
case = os.environ["CASE"]
sample = os.environ["SAMPLE"]
proofci_sha = os.environ["PROOFCI_SHA"]
fixture_base = os.environ["FIXTURE_BASE"]
comment_head = os.environ["COMMENT_HEAD"]
image = os.environ.get("IMAGE", "unknown")


def read_text(name, default=""):
    try:
        return (root / name).read_text().strip()
    except OSError:
        return default


def read_int(name, default=None):
    try:
        return int(read_text(name))
    except (TypeError, ValueError):
        return default


report_path = root / "benchmark-report.json"
report = None
if report_path.is_file():
    try:
        report = json.loads(report_path.read_text())
    except ValueError:
        report = None

status = read_int("verify-status", -1)
candidate_sha = read_text("candidate-sha", comment_head)
expected_status = 0 if case == "comment-only" else 1
guarantees = []
if report:
    guarantees = [
        {
            "target": item.get("target"),
            "guarantee": item.get("guarantee"),
            "theorem": item.get("theorem"),
            "required": item.get("required"),
            "status": item.get("status"),
            "bridge": item.get("bridge"),
            "node_cases": item.get("node_cases"),
            "proof_cause": item.get("proof_cause"),
        }
        for item in report.get("guarantees") or []
    ]

behavior = (report or {}).get("behavior") or []
notes = (report or {}).get("notes") or []
required_note = next((n for n in notes if n.startswith("behaviour compared with the base:")), "")
broad_note = next((n for n in notes if re.match(r"compared \d+ of \d+ exports", n)), "")
required_match = re.search(r"behaviour compared with the base: (\d+) functions, (\d+) differ", required_note)
broad_match = re.search(r"compared (\d+) of (\d+) exports of the modules the pull request affected, (\d+) differ", broad_note)
target_function = "src/config/price.ts::deriveAuctionPricing"
target_behavior = next((entry for entry in behavior if entry.get("function") == target_function), None)
pricing_difference_count = 0
if target_behavior:
    pricing_difference_count = target_behavior.get("count") or len(target_behavior.get("differences") or [])

coverage = {
    "required_note": required_note,
    "required_compared": int(required_match.group(1)) if required_match else None,
    "required_differing": int(required_match.group(2)) if required_match else None,
    "broad_note": broad_note,
    "broad_compared": int(broad_match.group(1)) if broad_match else None,
    "broad_exports": int(broad_match.group(2)) if broad_match else None,
    "broad_differing": int(broad_match.group(3)) if broad_match else None,
    "listed_entries": len(behavior),
    "listed_broad_entries": sum(1 for entry in behavior if entry.get("broad")),
    "listed_skipped": sum(1 for entry in behavior if entry.get("skipped")),
    "listed_not_compared": sum(1 for entry in behavior if entry.get("compared") is False),
    "listed_infrastructure_failures": sum(1 for entry in behavior if entry.get("infrastructure")),
    "unexamined_exports": [
        {"function": entry.get("function"), "reason": entry.get("reason")}
        for entry in behavior
        if entry.get("broad") and entry.get("compared") is False
    ],
}

errors = []
if not report:
    errors.append("benchmark-report.json is missing or invalid")
if status != expected_status:
    errors.append(f"verifier exit status {status}, expected {expected_status}")
if status == 2:
    errors.append("verifier reported infrastructure/configuration failure")

if report:
    required = [item for item in guarantees if item.get("required")]
    verified = [item for item in required if item.get("status") == "verified"]
    if case == "comment-only":
        if report.get("passed") is not True:
            errors.append("comment-only candidate did not pass")
        if len(required) != 3 or len(verified) != 3:
            errors.append(f"comment-only guarantees verified {len(verified)} of {len(required)}, expected 3 of 3")
        if required_match and int(required_match.group(2)) != 0:
            errors.append("comment-only candidate had a required behavior difference")
    else:
        if report.get("passed") is not False:
            errors.append("planted pricing defect did not block")
        if not target_behavior or target_behavior.get("compared") is not True or pricing_difference_count == 0:
            errors.append("planted pricing defect produced no compared deriveAuctionPricing behavior difference")
    if coverage["listed_infrastructure_failures"]:
        errors.append("behavior coverage contains an infrastructure failure")

verdict = {
    "schema": 1,
    "case": case,
    "sample": int(sample),
    "runner": {
        "name": os.environ.get("RUNNER_NAME"),
        "os": os.environ.get("RUNNER_OS"),
        "arch": os.environ.get("RUNNER_ARCH"),
        "image_version": os.environ.get("ImageVersion"),
    },
    "workflow": {
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "job": os.environ.get("GITHUB_JOB"),
        "run_url": f"https://github.com/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}",
    },
    "source": {
        "proofci_sha": proofci_sha,
        "proofci_checkout_clean": read_text("proofci-clean") == "yes",
        "fixture_base": fixture_base,
        "comment_head": comment_head,
        "candidate_sha": candidate_sha,
        "candidate_built_in_job": case == "pricing-defect",
        "pricing_defect": "floorPriceX96 is one tickSpacing too high" if case == "pricing-defect" else None,
        "image": image,
        "image_id": read_text("image-id"),
        "image_base": os.environ.get("COMPAT_IMAGE"),
    },
    "result": {
        "verifier_exit_status": status,
        "expected_exit_status": expected_status,
        "passed": (report or {}).get("passed"),
        "required_verdict": "pass" if case == "comment-only" else "block",
        "verdict_correct": not errors,
        "errors": errors,
    },
    "timings_seconds": {
        "image_pull": read_int("image-pull.seconds"),
        "image_build": read_int("image-build.seconds"),
        "verifier_wall": read_int("verify-wall.seconds"),
        "report": (report or {}).get("timings_seconds") or {},
    },
    "guarantees": guarantees,
    "bridge_summary": (report or {}).get("bridge_summary") or {},
    "behavior_coverage": coverage,
    "pricing_behavior_difference_count": pricing_difference_count,
    "proof_diagnostics": (report or {}).get("proof_diagnostics"),
    "notes": notes,
}

(root / "verdict.json").write_text(json.dumps(verdict, indent=2) + "\n")
print(json.dumps({
    "case": case,
    "sample": sample,
    "status": status,
    "passed": verdict["result"]["passed"],
    "correct": not errors,
    "coverage": coverage,
    "timings": verdict["timings_seconds"],
}, indent=2))
if errors:
    for error in errors:
        print(f"::error::{error}")
    sys.exit(1)
