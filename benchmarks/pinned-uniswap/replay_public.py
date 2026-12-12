#!/usr/bin/env python3
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

root = Path(os.environ.get("BENCH_ROOT", "."))
report_path = root / "benchmark-report.json"
out_path = root / "public-replay.json"
target = "src/config/price.ts::requiredCurrencyRaised"
started = time.monotonic()
result = {
    "target": target,
    "public_interface": "proofci local --replay",
    "ran": False,
    "status": None,
    "verdict": None,
    "errors": [],
}

def finish(status=0):
    result["seconds"] = round(time.monotonic() - started, 1)
    out_path.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return status

try:
    report = json.loads(report_path.read_text())
except Exception as error:
    result["errors"].append(f"benchmark-report.json is missing or invalid: {error}")
    sys.exit(finish(0))

item = next((entry for entry in report.get("reproductions") or []
             if entry.get("function") == target and entry.get("payload") and entry.get("command")), None)
context = report.get("replay_context") or {}
if item is None:
    result["errors"].append(f"no embedded replay payload and command for {target}")
    sys.exit(finish(0))
expected_base = os.environ.get("FIXTURE_BASE")
expected_head = (root / "candidate-sha").read_text().strip() if (root / "candidate-sha").is_file() else None
expected_image = os.environ.get("CANDIDATE_IMAGE")
pin_errors = []
if context.get("base") != expected_base:
    pin_errors.append(f"replay context base is {context.get('base')}, expected {expected_base}")
if context.get("head") != expected_head:
    pin_errors.append(f"replay context head is {context.get('head')}, expected {expected_head}")
if context.get("image") != expected_image:
    pin_errors.append(f"replay context image is {context.get('image')}, expected {expected_image}")
if context.get("path") != "benchmarks/uniswap":
    pin_errors.append(f"replay context path is {context.get('path')}, expected benchmarks/uniswap")
if context.get("policy") != "base":
    pin_errors.append(f"replay context policy is {context.get('policy')}, expected base")
if context.get("image_provenance") != "override":
    pin_errors.append(f"replay context image provenance is {context.get('image_provenance')}, expected override")
if pin_errors:
    result["errors"].extend(pin_errors)
    sys.exit(finish(0))
try:
    argv = shlex.split(item["command"])
except ValueError as error:
    result["errors"].append(f"the embedded replay command did not parse: {error}")
    sys.exit(finish(0))
expected = [
    "proofci", "local", "--repo", ".", "--replay", item["payload"],
    "--base", context.get("base"), "--head", context.get("head"),
    "--image", context.get("image"), "--path", context.get("path"), "--fetch",
]
if argv != expected:
    result["errors"].append("the embedded replay command did not match its validated structured fields")
    sys.exit(finish(0))

head_repo = root / "bench-run" / ".proofci" / "head"
result.update({
    "argv": argv,
    "cwd": str(head_repo),
    "context": context,
    "input": item.get("input"),
    "expectedBaseOutcome": item.get("baseOutcome"),
    "expectedHeadOutcome": item.get("headOutcome"),
})
try:
    done = subprocess.run(argv, cwd=head_repo, text=True, capture_output=True, timeout=900)
except Exception as error:
    result["errors"].append(f"public replay could not start or finish: {error}")
    sys.exit(finish(0))

result["ran"] = True
result["status"] = done.returncode
(root / "public-replay.stdout").write_text(done.stdout)
(root / "public-replay.stderr").write_text(done.stderr)
try:
    document = json.loads(done.stdout)
except ValueError:
    document = None
    result["errors"].append("public replay stdout was not the documented JSON verdict")
if document:
    result["verdict"] = {
        "status": document.get("status"),
        "reproduced": document.get("reproduced"),
        "outcomeMatchesRecord": document.get("outcomeMatchesRecord"),
        "traceMatchesRecord": document.get("traceMatchesRecord"),
        "inputText": document.get("inputText"),
        "baseOutcome": document.get("baseOutcome"),
        "headOutcome": document.get("headOutcome"),
        "base": document.get("base"),
        "head": document.get("head"),
    }
    if document.get("base") != expected_base or document.get("head") != expected_head:
        result["errors"].append(
            f"public replay resolved pins {document.get('base')}/{document.get('head')}, "
            f"expected {expected_base}/{expected_head}")
    if document.get("inputText") != item.get("input"):
        result["errors"].append("public replay inputText does not match the embedded evidence input")
    if document.get("outcomeMatchesRecord") is not True or document.get("traceMatchesRecord") is not True:
        result["errors"].append("public replay did not match both the recorded outcome and trace exactly")
if done.returncode != 0:
    result["errors"].append(f"public replay exited {done.returncode}, expected 0")
if not document or document.get("status") != "reproduced":
    result["errors"].append("public replay did not report status reproduced")
sys.exit(finish(0))
