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
compat_image = os.environ.get("COMPAT_IMAGE", "")

pricing_function = "src/config/price.ts::deriveAuctionPricing"
bigint_function = "src/config/price.ts::requiredCurrencyRaised"
expect = {
    "comment-only": {"status": 0, "passed": True, "required_differing": 0, "broad_differing": 0},
    "pricing-defect": {"status": 1, "passed": False, "required_differing": 1, "broad_differing": 0},
    "bigint-defect": {"status": 0, "passed": True, "required_differing": 0, "broad_differing": 1},
}[case]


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


def read_json(name):
    try:
        return json.loads((root / name).read_text())
    except (OSError, ValueError):
        return None


report = read_json("benchmark-report.json")
public_replay = read_json("public-replay.json")
equivalence_result = read_json("equivalence-result.json")
status = read_int("verify-status", -1)
candidate_sha = read_text("candidate-sha", comment_head)
candidate_parent = read_text("candidate-parent")
fixture_base_sha = read_text("fixture-base-sha")
comment_head_sha = read_text("comment-head-sha")
candidate_diff = read_text("candidate.diff")
runner_environment = read_text("runner-environment.txt")
pip_freeze = read_text("proofci-cli-pip-freeze.txt")
pip_install_log = read_text("pip-install.log")
cli_help = read_text("proofci-cli-help.txt")
cli_pip_show = read_text("proofci-cli-pip-show.txt")
compat_digests = read_text("compat-image-digests")
image_id = read_text("image-id")
compat_image_id = read_text("compat-image-id")
capture_log = read_text("capture-equivalence.log")

typescript_source = ""
try:
    typescript_source = (root / "proofci-src" / "proofci" / "typescript.py").read_text()
except OSError:
    pass
node_timeout_match = re.search(r"^NODE_COMPARISON_TIMEOUT = (\d+)$", typescript_source, re.M)
behavior_budget_match = re.search(r'PROOFCI_BEHAVIOR_BUDGET"\) or (\d+)\)', typescript_source)
node_comparison_timeout = int(node_timeout_match.group(1)) if node_timeout_match else None
behavior_budget = int(behavior_budget_match.group(1)) if behavior_budget_match else None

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
skip_notes = [n for n in notes if n.startswith("not compared with the base: ")]

pricing_behavior = next((entry for entry in behavior if entry.get("function") == pricing_function), None)
bigint_behavior = next((entry for entry in behavior if entry.get("function") == bigint_function), None)
pricing_difference_count = 0
if pricing_behavior:
    pricing_difference_count = pricing_behavior.get("count") or len(pricing_behavior.get("differences") or [])
bigint_difference_count = 0
if bigint_behavior:
    bigint_difference_count = bigint_behavior.get("count") or len(bigint_behavior.get("differences") or [])

unexamined_exports = [
    {"function": entry.get("function"), "reason": entry.get("reason")}
    for entry in behavior
    if entry.get("broad") and entry.get("compared") is False
]
budget_skips = [
    entry for entry in unexamined_exports
    if "not examined before the behaviour comparison stopped" in (entry.get("reason") or "")
    or "behaviour comparison could not run to completion" in (entry.get("reason") or "")
]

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
    "skip_reasons": skip_notes,
    "unexamined_exports": unexamined_exports,
    "budget_skips": budget_skips,
}

phases = (equivalence_result or {}).get("phases") or {}
broad_witness_coverage = (equivalence_result or {}).get("broad") or {}
required_lane_seconds = phases.get("required")
broad_lane_seconds = phases.get("broad")
report_timings = (report or {}).get("timings_seconds") or {}
verifier_wall = read_int("verify-wall.seconds")

errors = []
if not report:
    errors.append("benchmark-report.json is missing or invalid")
if status != expect["status"]:
    errors.append(f"verifier exit status {status}, expected {expect['status']}")
if status == 2:
    errors.append("verifier reported infrastructure/configuration failure")

# Hosted-runner and immutable-input evidence.
required_evidence_files = [
    "verifier.log", "benchmark-report.json", "benchmark-summary.md", "candidate-sha",
    "candidate-parent", "fixture-base-sha", "comment-head-sha", "verify-status",
    "verify-wall.seconds", "image-pull.seconds", "image-build.seconds", "image-pull.log",
    "image-build.log", "image-id", "compat-image-id", "compat-image-digests", "proofci-clean",
    "runner-environment.txt", "equivalence-result.json", "capture-equivalence.log",
    "proofci-cli-help.txt", "proofci-cli-pip-show.txt", "proofci-cli-pip-freeze.txt",
    "proofci-cli-provenance.txt", "pip-install.log",
]
if case != "comment-only":
    required_evidence_files.append("candidate.diff")
if case == "bigint-defect":
    required_evidence_files += ["public-replay.json", "public-replay.stdout", "public-replay.stderr"]
missing_evidence = [name for name in required_evidence_files if not (root / name).is_file()]
if missing_evidence:
    errors.append(f"required immutable evidence files are missing: {missing_evidence}")
if os.environ.get("RUNNER_OS") != "Linux":
    errors.append(f"runner OS is {os.environ.get('RUNNER_OS')}, expected Linux")
if os.environ.get("RUNNER_ARCH") != "X64":
    errors.append(f"runner architecture is {os.environ.get('RUNNER_ARCH')}, expected X64")
if not os.environ.get("ImageVersion"):
    errors.append("hosted runner image version is missing")
if not re.search(r"Python 3\.12\.", runner_environment):
    errors.append("runner environment does not record the pinned Python 3.12 runtime")
if "Server:" not in runner_environment:
    errors.append("runner environment does not record a Docker server")
if read_text("proofci-clean") != "yes":
    errors.append("the pinned ProofCI checkout was not proved clean")
if fixture_base_sha != fixture_base:
    errors.append(f"fixture base checkout is {fixture_base_sha}, expected {fixture_base}")
if comment_head_sha != comment_head:
    errors.append(f"comment candidate checkout started at {comment_head_sha}, expected {comment_head}")
if case == "comment-only":
    if candidate_sha != comment_head:
        errors.append(f"comment-only candidate is {candidate_sha}, expected unchanged {comment_head}")
    if candidate_diff:
        errors.append("comment-only case unexpectedly has candidate.diff")
else:
    if candidate_sha == comment_head:
        errors.append(f"{case} candidate was not advanced beyond {comment_head}")
    if candidate_parent != comment_head:
        errors.append(f"{case} candidate parent is {candidate_parent}, expected {comment_head}")
    expected_defect = ("rawFloorPriceX96 - (rawFloorPriceX96 % tickSpacing) + tickSpacing"
                       if case == "pricing-defect" else
                       "(floorPriceX96 * auctionSupply) / Q96 + 1n")
    if expected_defect not in candidate_diff:
        errors.append(f"{case} candidate.diff does not contain the exact planted expression")
if compat_image and compat_image.rsplit("@", 1)[-1] not in compat_digests:
    errors.append("the pulled compatibility image digest list does not contain the pinned digest")
if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
    errors.append(f"candidate image id {image_id!r} is not an immutable sha256 image id")
if not re.fullmatch(r"sha256:[0-9a-f]{64}", compat_image_id):
    errors.append(f"compatibility image id {compat_image_id!r} is not an immutable sha256 image id")

# Public SDK provenance.
freeze_lower = pip_freeze.lower()
if not any(re.fullmatch(r"proofci @ file://.*/proofci-src", line.strip())
           for line in freeze_lower.splitlines()):
    errors.append("pip freeze does not show the public CLI installed from ./proofci-src")
if "pyyaml==6.0.2" not in freeze_lower:
    errors.append("pip freeze does not pin the CLI dependency as PyYAML==6.0.2")
if "successfully installed proofci-0.3.2" not in pip_install_log.lower():
    errors.append("pip install evidence does not show a successful proofci 0.3.2 install")
if "local" not in cli_help or "replay" not in cli_help:
    errors.append("proofci --help does not expose the public local/replay interface")
if "Version: 0.3.2" not in cli_pip_show:
    errors.append("pip show does not report proofci version 0.3.2")

# Behaviour phase budget witness. result.json is copied read-only from the
# verifier container; the report itself intentionally carries only aggregate time.
if node_comparison_timeout != 120:
    errors.append(f"NODE_COMPARISON_TIMEOUT is {node_comparison_timeout}, expected 120")
if behavior_budget != 90:
    errors.append(f"default PROOFCI_BEHAVIOR_BUDGET is {behavior_budget}, expected 90")
if not equivalence_result:
    errors.append("equivalence-result.json was not captured or is invalid")
else:
    for lane, value in (("required", required_lane_seconds), ("broad", broad_lane_seconds)):
        if not isinstance(value, (int, float)) or value < 0:
            errors.append(f"{lane} behaviour lane timing is missing or invalid: {value!r}")
        elif value > (node_comparison_timeout or 120) + 5:
            errors.append(f"{lane} behaviour lane took {value}s, outside the 120s comparison envelope")
    if isinstance(required_lane_seconds, (int, float)) and isinstance(broad_lane_seconds, (int, float)):
        report_equivalence = report_timings.get("equivalence")
        if isinstance(report_equivalence, (int, float)) and max(required_lane_seconds, broad_lane_seconds) > report_equivalence + 1:
            errors.append("split behaviour lane timings exceed the report's aggregate equivalence timing")
if budget_skips:
    errors.append(f"behaviour comparison hit its budget before complete coverage: {budget_skips}")
if verifier_wall is not None and isinstance(report_timings.get("total"), (int, float)):
    if verifier_wall + 1 < report_timings["total"]:
        errors.append(f"verifier wall time {verifier_wall}s is below impossible report total {report_timings['total']}s")

if report:
    required = [item for item in guarantees if item.get("required")]
    verified = [item for item in required if item.get("status") == "verified"]
    if report.get("passed") is not expect["passed"]:
        errors.append(f"report passed is {report.get('passed')}, expected {expect['passed']}")
    if report.get("language") != "typescript":
        errors.append(f"report language is {report.get('language')}, expected typescript")
    if report.get("policy_source") != "base":
        errors.append(f"report policy source is {report.get('policy_source')}, expected base")
    if report.get("policy_changes"):
        errors.append(f"fixture unexpectedly changed policy: {report.get('policy_changes')}")
    if report.get("invalid_contract"):
        errors.append("report marks the fixture contract invalid")
    if report.get("first_adoption"):
        errors.append("fixture was incorrectly treated as a first adoption")
    if report.get("error"):
        errors.append("report carries an infrastructure error marker")
    if expect["passed"] and (len(required) != 3 or len(verified) != 3):
        errors.append(f"guarantees verified {len(verified)} of {len(required)}, expected 3 of 3")
    bridge_summary = report.get("bridge_summary") or {}
    if (bridge_summary.get("proved"), bridge_summary.get("tested"), bridge_summary.get("failed")) != (2, 0, 0):
        errors.append(f"bridge summary is {bridge_summary}, expected 2 proved, 0 tested, 0 failed")
    if coverage["required_compared"] != 2:
        errors.append(f"required comparisons cover {coverage['required_compared']} functions, expected 2")
    if coverage["required_differing"] != expect["required_differing"]:
        errors.append(f"required differences {coverage['required_differing']}, expected {expect['required_differing']}")
    if (coverage["broad_compared"], coverage["broad_exports"]) != (8, 9):
        errors.append(f"broad coverage is {coverage['broad_compared']} of {coverage['broad_exports']}, expected 8 of 9")
    if coverage["broad_differing"] != expect["broad_differing"]:
        errors.append(f"broad differences {coverage['broad_differing']}, expected {expect['broad_differing']}")
    if coverage["listed_infrastructure_failures"]:
        errors.append("behavior coverage contains an infrastructure failure")
    if coverage["listed_not_compared"] != 1 or coverage["listed_skipped"] != 1:
        errors.append(f"behavior skips/not-compared are {coverage['listed_skipped']}/{coverage['listed_not_compared']}, expected 1/1")
    if [entry["function"] for entry in unexamined_exports] != ["src/quickLaunch.ts::isQuickLaunch"]:
        errors.append(f"unexamined exports are {unexamined_exports}, expected only isQuickLaunch")
    if unexamined_exports and not all(entry.get("reason") for entry in unexamined_exports):
        errors.append("an unexamined export has no machine-readable skip cause")
    if any(entry.get("broad") and entry.get("blocking") is not False for entry in behavior):
        errors.append("a broad export entry is not advisory under the fixture policy")

    replay_context = report.get("replay_context") or {}
    expected_context = {
        "base": fixture_base,
        "head": candidate_sha,
        "image": image,
        "path": "benchmarks/uniswap",
        "policy": "base",
        "image_provenance": "override",
    }
    if replay_context != expected_context:
        errors.append(f"report replay_context is {replay_context}, expected {expected_context}")

    compared_differences = [entry for entry in behavior if entry.get("compared") is True and entry.get("differences")]
    reproductions = report.get("reproductions") or []
    for entry in compared_differences:
        reproduction = next((item for item in reproductions if item.get("function") == entry.get("function")), None)
        evidence = (entry.get("evidence") or [None])[0]
        if not reproduction or not reproduction.get("payload"):
            errors.append(f"{entry.get('function')} has a behavior difference without embedded exact replay evidence")
        elif evidence and reproduction.get("input") != evidence.get("inputText"):
            errors.append(f"{entry.get('function')} replay input does not match its behavior evidence")

    if case == "pricing-defect":
        if not pricing_behavior or pricing_behavior.get("compared") is not True or pricing_difference_count == 0:
            errors.append("planted pricing defect produced no compared deriveAuctionPricing behavior difference")
        if pricing_behavior and pricing_behavior.get("broad"):
            errors.append("pricing target difference was incorrectly classed as broad/advisory")
    else:
        if pricing_behavior and pricing_behavior.get("compared") is True and pricing_difference_count:
            errors.append("non-pricing case produced a deriveAuctionPricing difference")

    if case == "bigint-defect":
        if not bigint_behavior or bigint_behavior.get("compared") is not True or bigint_difference_count == 0:
            errors.append("planted bigint defect produced no compared requiredCurrencyRaised behavior difference")
        else:
            if bigint_behavior.get("broad") is not True:
                errors.append("requiredCurrencyRaised difference was not classed as broad")
            if bigint_behavior.get("blocking") is not False:
                errors.append("requiredCurrencyRaised broad difference was not advisory under the existing policy")
            if bigint_behavior.get("tested") != bigint_difference_count:
                errors.append(f"bigint difference count {bigint_difference_count} does not cover tested inputs {bigint_behavior.get('tested')}")
        reproduction = next((entry for entry in reproductions if entry.get("function") == bigint_function), None)
        if not reproduction or not reproduction.get("payload") or not reproduction.get("command"):
            errors.append("bigint difference has no embedded public replay payload and command")
        if not public_replay:
            errors.append("public-replay.json is missing or invalid")
        else:
            if public_replay.get("errors"):
                errors.extend(f"public replay: {error}" for error in public_replay["errors"])
            verdict = public_replay.get("verdict") or {}
            if public_replay.get("ran") is not True or public_replay.get("status") != 0:
                errors.append(f"public replay ran/status is {public_replay.get('ran')}/{public_replay.get('status')}, expected true/0")
            if (verdict.get("status") != "reproduced" or verdict.get("reproduced") is not True
                    or verdict.get("outcomeMatchesRecord") is not True or verdict.get("traceMatchesRecord") is not True):
                errors.append(f"public replay verdict is {verdict}, expected exact reproduced outcome and trace")
    elif bigint_behavior and bigint_behavior.get("compared") is True and bigint_difference_count:
        errors.append("non-bigint case produced a requiredCurrencyRaised difference")

verdict = {
    "schema": 3,
    "case": case,
    "sample": int(sample),
    "runner": {
        "name": os.environ.get("RUNNER_NAME"),
        "os": os.environ.get("RUNNER_OS"),
        "arch": os.environ.get("RUNNER_ARCH"),
        "environment": os.environ.get("RUNNER_ENVIRONMENT"),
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
        "fixture_base_sha": fixture_base_sha,
        "comment_head": comment_head,
        "comment_head_sha": comment_head_sha,
        "candidate_sha": candidate_sha,
        "candidate_parent": candidate_parent,
        "candidate_built_in_job": case != "comment-only",
        "pricing_defect": "floorPriceX96 is one tickSpacing too high" if case == "pricing-defect" else None,
        "bigint_defect": "requiredCurrencyRaised is one raw currency unit too high" if case == "bigint-defect" else None,
        "image": image,
        "image_id": image_id,
        "image_base": compat_image,
        "compat_image_id": compat_image_id,
    },
    "result": {
        "verifier_exit_status": status,
        "expected_exit_status": expect["status"],
        "passed": (report or {}).get("passed"),
        "required_verdict": "pass" if expect["passed"] else "block",
        "verdict_correct": not errors,
        "errors": errors,
    },
    "gate_classification": {
        "required_target_difference": "blocking gate",
        "broad_export_difference_under_fixture_policy": "advisory report, not a gate",
        "bigint_difference_blocking": (bigint_behavior or {}).get("blocking"),
        "bigint_difference_present_but_run_passed": bool(bigint_difference_count) and (report or {}).get("passed") is True,
    },
    "timings_seconds": {
        "image_pull": read_int("image-pull.seconds"),
        "image_build": read_int("image-build.seconds"),
        "verifier_wall": verifier_wall,
        "public_replay": (public_replay or {}).get("seconds"),
        "report": report_timings,
        "behavior_required_lane": required_lane_seconds,
        "behavior_broad_lane": broad_lane_seconds,
    },
    "budgets": {
        "bridge_timeout_seconds": 120,
        "bridge_budget_seconds": 900,
        "node_comparison_timeout_seconds": node_comparison_timeout,
        "behavior_budget_seconds": behavior_budget,
        "required_lane_seconds": required_lane_seconds,
        "broad_lane_seconds": broad_lane_seconds,
        "budget_skips": budget_skips,
        "witness_capture": capture_log,
        "witness_broad_coverage": broad_witness_coverage,
    },
    "guarantees": guarantees,
    "bridge_summary": (report or {}).get("bridge_summary") or {},
    "behavior_coverage": coverage,
    "pricing_behavior_difference_count": pricing_difference_count,
    "bigint_behavior_difference_count": bigint_difference_count,
    "bigint_behavior": bigint_behavior,
    "replay_context": (report or {}).get("replay_context"),
    "public_replay": public_replay,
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
    "gate_classification": verdict["gate_classification"],
    "budgets": verdict["budgets"],
    "timings": verdict["timings_seconds"],
}, indent=2))
if errors:
    for error in errors:
        print(f"::error::{error}")
    sys.exit(1)
