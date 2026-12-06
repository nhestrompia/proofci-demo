#!/usr/bin/env python3
"""Aggregate the v0.3.2 production-path release benchmark."""

import json
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

TREATMENTS = ("before", "after")
CASES = ("rust-clean", "rust-failing", "ts-clean", "ts-failing")
SAMPLES = (1, 2, 3, 4)
EXPECTED_LANGUAGE = {
    "rust-clean": "rust",
    "rust-failing": "rust",
    "ts-clean": "typescript",
    "ts-failing": "typescript",
}
EXPECTED_PASSED = {
    "rust-clean": True,
    "rust-failing": False,
    "ts-clean": True,
    "ts-failing": False,
}
EXPECTED_PATH = {
    "rust-clean": ".",
    "rust-failing": "benchmarks/ledger-failing",
    "ts-clean": "benchmarks/ts-real",
    "ts-failing": "benchmarks/ts-real-failing",
}
ARTIFACT_RE = re.compile(
    r"^proofci-v032-evidence-(before|after)-(rust-clean|rust-failing|ts-clean|ts-failing)-s([1-4])-r[0-9]+$"
)


def parse_time(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def seconds_between(start, end):
    start = parse_time(start)
    end = parse_time(end)
    if start is None or end is None:
        return None
    return (end - start).total_seconds()


def read_env(path):
    result = {}
    if not path.exists():
        return result
    for line in path.read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    return result


def guarantee_tuple(report):
    return [
        {
            "theorem": item.get("theorem"),
            "status": item.get("status"),
            "reason": item.get("reason"),
            "function": item.get("function"),
        }
        for item in report.get("guarantees", [])
    ]


def median(values):
    return statistics.median(values) if values else None


def main():
    if len(sys.argv) != 5:
        raise SystemExit("usage: release_v032_aggregate.py ARTIFACTS_DIR JOBS_JSON OUT_DIR RUN_URL")
    artifacts_dir = Path(sys.argv[1])
    jobs = json.loads(Path(sys.argv[2]).read_text())
    out = Path(sys.argv[3])
    run_url = sys.argv[4]
    out.mkdir(parents=True, exist_ok=True)

    rows = []
    errors = []
    seen = set()

    for artifact in sorted(artifacts_dir.iterdir() if artifacts_dir.exists() else []):
        if not artifact.is_dir():
            continue
        match = ARTIFACT_RE.match(artifact.name)
        if not match:
            continue
        treatment, case, sample_text = match.groups()
        sample = int(sample_text)
        key = (treatment, case, sample)
        if key in seen:
            errors.append(f"duplicate artifact for {treatment} {case} sample {sample}")
            continue
        seen.add(key)

        context = read_env(artifact / "context.env")
        ended = read_env(artifact / "ended.env")
        resolution = read_env(artifact / "image-resolution.env")
        report_path = artifact / "report.json"
        row = {
            "treatment": treatment,
            "case": case,
            "sample": sample,
            "artifact": artifact.name,
            "context": context,
            "ended": ended,
            "resolution": resolution,
        }
        if not report_path.exists():
            errors.append(f"missing report.json for {treatment} {case} sample {sample}")
            rows.append(row)
            continue

        report = json.loads(report_path.read_text())
        replay = report.get("replay_context") or {}
        row.update({
            "passed": report.get("passed"),
            "language": report.get("language"),
            "report_total_seconds": (report.get("timings_seconds") or {}).get("total"),
            "report_timings_seconds": report.get("timings_seconds") or {},
            "replay_context": replay,
            "guarantees": guarantee_tuple(report),
        })

        expected_passed = EXPECTED_PASSED[case]
        if report.get("passed") is not expected_passed:
            errors.append(f"{treatment} {case} sample {sample}: passed={report.get('passed')}, expected {expected_passed}")
        if report.get("language") != EXPECTED_LANGUAGE[case]:
            errors.append(f"{treatment} {case} sample {sample}: language={report.get('language')}")
        if replay.get("image_provenance") != "verified":
            errors.append(f"{treatment} {case} sample {sample}: image provenance is {replay.get('image_provenance')!r}, not verified")
        if replay.get("base") != context.get("fixture_base"):
            errors.append(f"{treatment} {case} sample {sample}: base mismatch {replay.get('base')} != {context.get('fixture_base')}")
        if replay.get("head") != context.get("consumer_sha"):
            errors.append(f"{treatment} {case} sample {sample}: head mismatch {replay.get('head')} != {context.get('consumer_sha')}")
        if replay.get("path") != EXPECTED_PATH[case]:
            errors.append(f"{treatment} {case} sample {sample}: path mismatch {replay.get('path')}")
        if resolution.get("selected_resolution") not in {"language", "full"}:
            errors.append(f"{treatment} {case} sample {sample}: signed image resolution was not identified")
        if resolution.get("selected_resolution") == "language" and resolution.get("selected_digest") != resolution.get("language_digest"):
            errors.append(f"{treatment} {case} sample {sample}: language digest mismatch")
        if resolution.get("selected_resolution") == "full" and resolution.get("selected_digest") != resolution.get("full_digest"):
            errors.append(f"{treatment} {case} sample {sample}: full digest mismatch")
        rows.append(row)

    expected_keys = {(t, c, s) for t in TREATMENTS for c in CASES for s in SAMPLES}
    for treatment, case, sample in sorted(expected_keys - seen):
        errors.append(f"missing artifact for {treatment} {case} sample {sample}")

    job_by_name = {job.get("name"): job for job in jobs}
    for row in rows:
        job_name = f"s{row['sample']} {row['treatment']} {row['case']}"
        job = job_by_name.get(job_name)
        if not job:
            errors.append(f"missing Actions job record for {job_name}")
            continue
        row["job"] = {
            "id": job.get("id"),
            "html_url": job.get("html_url"),
            "status": job.get("status"),
            "conclusion": job.get("conclusion"),
            "started_at": job.get("started_at"),
            "completed_at": job.get("completed_at"),
        }
        step_name = f"production {row['treatment']} ProofCI consumer check"
        step = next((item for item in job.get("steps", []) if item.get("name") == step_name), None)
        if not step:
            errors.append(f"missing action step timing for {job_name}")
            continue
        row["action_step"] = step
        row["action_step_seconds"] = seconds_between(step.get("started_at"), step.get("completed_at"))
        row["job_seconds"] = seconds_between(job.get("started_at"), job.get("completed_at"))
        if row["action_step_seconds"] is None:
            errors.append(f"incomplete action step timing for {job_name}")

    # Exact theorem/status/reason parity, with function retained to avoid collisions.
    parity = {}
    for case in CASES:
        case_rows = [row for row in rows if row.get("case") == case and "guarantees" in row]
        for sample in SAMPLES:
            before = next((row for row in case_rows if row["treatment"] == "before" and row["sample"] == sample), None)
            after = next((row for row in case_rows if row["treatment"] == "after" and row["sample"] == sample), None)
            if not before or not after:
                continue
            exact = before["guarantees"] == after["guarantees"]
            parity[f"{case}-s{sample}"] = {
                "exact": exact,
                "before_count": len(before["guarantees"]),
                "after_count": len(after["guarantees"]),
            }
            if not exact:
                errors.append(f"guarantee theorem/status/reason parity mismatch for {case} sample {sample}")

    summary = {"run_url": run_url, "rows": rows, "parity": parity, "cases": {}, "errors": errors}
    for case in CASES:
        case_summary = {}
        for treatment in TREATMENTS:
            selected = [row for row in rows if row.get("case") == case and row.get("treatment") == treatment]
            action_times = [row["action_step_seconds"] for row in selected if row.get("action_step_seconds") is not None]
            report_times = [row["report_total_seconds"] for row in selected if isinstance(row.get("report_total_seconds"), (int, float))]
            case_summary[treatment] = {
                "samples": len(selected),
                "action_step_seconds": sorted(action_times),
                "median_action_step_seconds": median(action_times),
                "report_total_seconds": sorted(report_times),
                "median_report_total_seconds": median(report_times),
            }
        before_action = case_summary["before"]["median_action_step_seconds"]
        after_action = case_summary["after"]["median_action_step_seconds"]
        before_report = case_summary["before"]["median_report_total_seconds"]
        after_report = case_summary["after"]["median_report_total_seconds"]
        case_summary["median_action_reduction_percent"] = (
            round((before_action - after_action) * 100.0 / before_action, 1)
            if before_action and after_action is not None else None
        )
        case_summary["median_report_total_reduction_percent"] = (
            round((before_report - after_report) * 100.0 / before_report, 1)
            if before_report and after_report is not None else None
        )
        summary["cases"][case] = case_summary

    # Planned treatment order is AB/BA/AB/BA in the workflow matrix. Record the
    # actual start ordering as evidence; independent fresh runners mean there is
    # no within-runner warm-cache ordering effect.
    order_evidence = []
    for case in CASES:
        for sample in SAMPLES:
            pair = [row for row in rows if row.get("case") == case and row.get("sample") == sample and row.get("job")]
            if len(pair) != 2:
                continue
            ordered = sorted(pair, key=lambda row: row["job"].get("started_at") or "")
            order_evidence.append({
                "case": case,
                "sample": sample,
                "actual_start_order": [row["treatment"] for row in ordered],
                "start_offsets_seconds": [
                    seconds_between(ordered[0]["job"].get("started_at"), row["job"].get("started_at")) or 0
                    for row in ordered
                ],
            })
    summary["actual_start_order"] = order_evidence

    (out / "benchmark-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")

    lines = [
        "# ProofCI v0.3.2 production cold Action benchmark",
        "",
        f"Run: {run_url}",
        "",
        "Each row is one fresh `ubuntu-24.04` GitHub-hosted runner. The Action used normal signed full/language image resolution; no image override was supplied. `Action s` is the complete composite Action step duration from the GitHub Actions API, including checkout, provenance verification, image pull, verification, and report upload work inside the Action. `Verifier s` is the report's internal `timings_seconds.total`.",
        "",
        "| case | treatment | samples | median Action s | Action samples | median verifier s | verifier samples | median Action reduction |",
        "| --- | --- | ---: | ---: | --- | ---: | --- | ---: |",
    ]
    for case in CASES:
        data = summary["cases"][case]
        for treatment in TREATMENTS:
            item = data[treatment]
            reduction = ""
            if treatment == "after" and data["median_action_reduction_percent"] is not None:
                reduction = f"{data['median_action_reduction_percent']:.1f}%"
            lines.append(
                "| {case} | {treatment} | {samples} | {action_med} | {action_times} | {report_med} | {report_times} | {reduction} |".format(
                    case=case,
                    treatment=treatment,
                    samples=item["samples"],
                    action_med="missing" if item["median_action_step_seconds"] is None else f"{item['median_action_step_seconds']:.0f}",
                    action_times=", ".join(f"{value:.0f}" for value in item["action_step_seconds"]),
                    report_med="missing" if item["median_report_total_seconds"] is None else f"{item['median_report_total_seconds']:.1f}",
                    report_times=", ".join(f"{value:.1f}" for value in item["report_total_seconds"]),
                    reduction=reduction,
                )
            )
    lines += [
        "",
        "## Exact result parity",
        "",
    ]
    for name, item in sorted(parity.items()):
        lines.append(f"- `{name}`: theorem/status/reason tuples exact match: `{str(item['exact']).lower()}` ({item['before_count']} before, {item['after_count']} after)")
    lines += [
        "",
        "## Provenance and fixture identity",
        "",
    ]
    for row in sorted(rows, key=lambda item: (item["case"], item["sample"], item["treatment"])):
        replay = row.get("replay_context") or {}
        resolution = row.get("resolution") or {}
        lines.append(
            "- `{case}` sample {sample} `{treatment}`: `{resolution}` image `{image}`, provenance `{provenance}`, base `{base}`, head `{head}`".format(
                case=row["case"],
                sample=row["sample"],
                treatment=row["treatment"],
                resolution=resolution.get("selected_resolution", "unknown"),
                image=replay.get("image", "missing"),
                provenance=replay.get("image_provenance", "missing"),
                base=replay.get("base", "missing"),
                head=replay.get("head", "missing"),
            )
        )
    lines += [
        "",
        "## Balanced order evidence",
        "",
        "The matrix plans treatment order as before/after, after/before, before/after, after/before across samples 1–4 for every case. Every measurement uses a separate fresh runner, so no second treatment can reuse the first treatment's image or workspace. Actual observed start order:",
        "",
    ]
    for item in order_evidence:
        lines.append(
            f"- `{item['case']}` sample {item['sample']}: {' then '.join(item['actual_start_order'])}"
        )
    if errors:
        lines += ["", "## Validation errors", ""]
        lines += [f"- {error}" for error in errors]
    (out / "benchmark-summary.md").write_text("\n".join(lines) + "\n")

    print(json.dumps({"errors": errors, "cases": summary["cases"]}, indent=2, sort_keys=True))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
