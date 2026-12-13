#!/usr/bin/env python3
import json
import sys
from pathlib import Path


def read_env(path):
    values = {}
    if not path.is_file():
        return values
    for line in path.read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values


def event_ms(event):
    if event.get("timeNano") is not None:
        return int(event["timeNano"]) / 1_000_000
    return float(event.get("time", 0)) * 1000


def event_action(event):
    return event.get("Action") or event.get("status") or ""


def load_events(path):
    events = []
    if not path.is_file():
        return events
    for line in path.read_text().splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (event.get("Type") or event.get("type") or "container") == "container":
            events.append(event)
    return sorted(events, key=event_ms)


def containers_in(events, start_ms, finish_ms):
    selected = [event for event in events if start_ms - 1000 <= event_ms(event) <= finish_ms + 1000]
    by_id = {}
    for event in selected:
        container = event.get("id") or event.get("Actor", {}).get("ID")
        if not container:
            continue
        entry = by_id.setdefault(container, {"events": [], "image": event.get("from")})
        entry["events"].append(event)
        if event.get("from"):
            entry["image"] = event["from"]
        action = event_action(event)
        if action == "start":
            entry["start_ms"] = event_ms(event)
        elif action == "die":
            entry["die_ms"] = event_ms(event)
    containers = [entry for entry in by_id.values() if "start_ms" in entry and "die_ms" in entry]
    containers.sort(key=lambda entry: entry["start_ms"])
    return containers


def window(events, timing, name):
    start_ms = float(timing[f"{name}_started_ms"])
    finish_ms = float(timing[f"{name}_finished_ms"])
    containers = containers_in(events, start_ms, finish_ms)
    result = {
        "wall_seconds": round((finish_ms - start_ms) / 1000, 3),
        "container_count": len(containers),
        "container_images": sorted({str(entry.get("image")) for entry in containers}),
    }
    if containers:
        first = containers[0]
        result["action_to_first_container_seconds"] = round((first["start_ms"] - start_ms) / 1000, 3)
        result["container_phase_seconds"] = round((containers[-1]["die_ms"] - first["start_ms"]) / 1000, 3)
    if len(containers) >= 1:
        result["fetch_container_seconds"] = round((containers[0]["die_ms"] - containers[0]["start_ms"]) / 1000, 3)
    if len(containers) >= 2:
        result["check_container_seconds"] = round((containers[1]["die_ms"] - containers[1]["start_ms"]) / 1000, 3)
        result["fetch_plus_check_container_seconds"] = round(
            result["fetch_container_seconds"] + result["check_container_seconds"], 3)
    return result


def main():
    directory = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("action-timing-evidence")
    context = read_env(directory / "context.env")
    expected = read_env(directory / "expected-image.env")
    timing = read_env(directory / "timing.env")
    events = load_events(directory / "docker-events.jsonl")
    trust = read_env(directory / "trust.env")
    summary = {
        "case": context.get("case"),
        "treatment": context.get("treatment"),
        "run_id": context.get("run_id"),
        "run_attempt": context.get("run_attempt"),
        "runner": context.get("runner_name"),
        "expected_image": expected.get("image"),
        "expected_digest": expected.get("digest"),
        "expected_variant": expected.get("variant"),
        "trust": trust,
        "cold": window(events, timing, "cold"),
        "repeat": window(events, timing, "repeat"),
    }
    (directory / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    lines = [
        "# Same-image consumer benchmark",
        "",
        f"- case: `{summary['case']}`",
        f"- treatment: `{summary['treatment']}`",
        f"- expected {summary['expected_variant']} image: `{summary['expected_image']}`",
        f"- cold wall: **{summary['cold']['wall_seconds']:.3f}s**; repeat wall: **{summary['repeat']['wall_seconds']:.3f}s**",
    ]
    for name in ("cold", "repeat"):
        row = summary[name]
        lines.append(
            f"- {name} fetch/check containers: "
            f"{row.get('fetch_container_seconds', 'n/a')}s / {row.get('check_container_seconds', 'n/a')}s; "
            f"first container after {row.get('action_to_first_container_seconds', 'n/a')}s"
        )
    if trust:
        lines += ["", "## Trust evidence", ""] + [f"- `{key}={value}`" for key, value in sorted(trust.items())]
    (directory / "summary.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
