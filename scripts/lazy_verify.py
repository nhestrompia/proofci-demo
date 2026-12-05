#!/usr/bin/env python3
"""Bootstrap and run the experimental authenticated lazy verifier filesystem.

This is measurement-only prototype code. Corrupt or missing filesystem content
fails closed: there is no fixture-derived allowlist and no production fallback.
"""

import concurrent.futures
import datetime
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "nhestrompia/proofci-toolchain"
REGISTRY_REPO = "nhestrompia/proofci-toolchain"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"


def timeout_env(name, default):
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


class Deadline:
    def __init__(self, seconds):
        self.seconds = seconds
        self.end = time.monotonic() + seconds

    def remaining(self):
        remaining = self.end - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"phase deadline of {self.seconds}s expired")
        return remaining


class Diagnostics:
    def __init__(self, work, started):
        self.work = work
        self.started = started
        self.phase = "setup"
        self.path = work / "diagnostics.jsonl"
        self.progress_path = work / "progress.json"
        self.lock = threading.Lock()

    def cache_counters(self, cache):
        files = 0
        raw_bytes = 0
        if cache and cache.exists():
            try:
                for entry in os.scandir(cache):
                    if entry.name.startswith("."):
                        continue
                    try:
                        stat = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if entry.is_file(follow_symlinks=False):
                        files += 1
                        raw_bytes += stat.st_size
            except FileNotFoundError:
                pass
        return files, raw_bytes

    def event(self, event, cache=None, mount=None, **fields):
        with self.lock:
            data = {
                "event": event,
                "phase": self.phase,
                "elapsed_seconds": round(time.monotonic() - self.started, 3),
                "utc": datetime.datetime.now(datetime.UTC).isoformat(timespec="milliseconds"),
            }
            if cache is not None:
                files, raw_bytes = self.cache_counters(cache)
                # Each first-use chunk produces one cache file, so this is also a
                # lower-bound proxy for the number of registry range requests.
                data.update({
                    "cache_chunk_files": files,
                    "cache_raw_bytes": raw_bytes,
                    "registry_requests_lower_bound": files,
                })
            if mount is not None:
                data["mount_process_running"] = mount.poll() is None
            data.update(fields)
            encoded = json.dumps(data, sort_keys=True)
            with open(self.path, "a") as handle:
                handle.write(encoded + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            tmp = self.progress_path.with_suffix(".tmp")
            tmp.write_text(encoded + "\n")
            tmp.replace(self.progress_path)
            print("LAZYFS_DIAG " + encoded, flush=True)

    def heartbeat(self, cache, mount, stop):
        while not stop.wait(timeout_env("LAZY_HEARTBEAT_SECONDS", 10)):
            try:
                self.event("heartbeat", cache=cache, mount=mount)
            except Exception as error:
                print(f"LAZYFS_DIAG heartbeat failed: {error}", flush=True)


def run(command, timeout=120, **kwargs):
    shown = [str(x).replace("Bearer " + TOKEN, "Bearer REDACTED") if "TOKEN" in globals() else str(x) for x in command]
    print("+", " ".join(shown), flush=True)
    try:
        return subprocess.run(command, check=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"command exceeded {timeout}s: {shown[0]}") from error


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(8 << 20), b""):
            h.update(block)
    return h.hexdigest()


def token():
    scope = urllib.parse.quote_plus(f"repository:{REGISTRY_REPO}:pull")
    with urllib.request.urlopen(f"https://ghcr.io/token?scope={scope}", timeout=30) as response:
        return json.load(response)["token"]


def fetch(url, output, expected_sha256=None, accept=None, range_header=None, timeout=120):
    timeout = max(1, int(timeout))
    command = [
        "curl", "-fsSL", "--retry", "2", "--max-time", str(timeout),
        "-o", str(output), "-H", f"Authorization: Bearer {TOKEN}",
    ]
    if accept:
        command += ["-H", f"Accept: {accept}"]
    if range_header:
        command += ["-H", f"Range: {range_header}"]
    command.append(url)
    run(command, timeout=timeout + 10, stdout=subprocess.DEVNULL)
    if expected_sha256 and sha256_file(output) != expected_sha256:
        raise RuntimeError(f"digest mismatch fetching {url}")
    return output


def bootstrap(work, artifact_digest, builder_commit, source_commit):
    deadline = Deadline(timeout_env("LAZY_BOOTSTRAP_TIMEOUT", 300))
    manifest_url = f"https://ghcr.io/v2/{REGISTRY_REPO}/manifests/{artifact_digest}"
    artifact_manifest = work / "oci-manifest.json"
    fetch(manifest_url, artifact_manifest, artifact_digest.removeprefix("sha256:"),
          accept=OCI_MANIFEST, timeout=min(90, deadline.remaining()))
    layers = json.loads(artifact_manifest.read_text())["layers"]
    by_title = {layer.get("annotations", {}).get("org.opencontainers.image.title"): layer for layer in layers}
    for title in ("root.json", "manifest.json.zst", "lazyfs", "pack.bin"):
        if title not in by_title:
            raise RuntimeError(f"lazyfs artifact is missing {title}")

    root_path = work / "root.json"
    root_desc = by_title["root.json"]
    fetch(f"https://ghcr.io/v2/{REGISTRY_REPO}/blobs/{root_desc['digest']}", root_path,
          root_desc["digest"].removeprefix("sha256:"), timeout=min(90, deadline.remaining()))
    root = json.loads(root_path.read_text())
    if root.get("schema") != "proofci-lazyfs-root-v1":
        raise RuntimeError("unexpected lazyfs root schema")
    manifest_path = work / "manifest.json.zst"
    man_desc = by_title["manifest.json.zst"]
    lazyfs = work / "lazyfs"
    bin_desc = by_title["lazyfs"]

    def verify_root():
        run([
            "gh", "attestation", "verify", str(root_path), "--repo", "nhestrompia/proofci",
            "--signer-workflow", "nhestrompia/proofci/.github/workflows/lazyfs-artifact.yml",
            "--source-ref", "refs/heads/t3/trace-cold-consumer-ci",
            "--source-digest", builder_commit,
        ], stdout=subprocess.DEVNULL, timeout=min(120, deadline.remaining()))

    def verify_source():
        # Match the production action's signed-provenance check for the source image.
        run([
            "gh", "attestation", "verify", f"oci://{root['source_image']}", "--repo", "nhestrompia/proofci",
            "--signer-workflow", "nhestrompia/proofci/.github/workflows/ci.yml",
            "--source-ref", "refs/heads/main", "--source-digest", source_commit,
        ], stdout=subprocess.DEVNULL, timeout=min(120, deadline.remaining()))

    def fetch_manifest():
        fetch(f"https://ghcr.io/v2/{REGISTRY_REPO}/blobs/{man_desc['digest']}", manifest_path,
              man_desc["digest"].removeprefix("sha256:"), timeout=min(90, deadline.remaining()))

    def fetch_lazyfs():
        fetch(f"https://ghcr.io/v2/{REGISTRY_REPO}/blobs/{bin_desc['digest']}", lazyfs,
              bin_desc["digest"].removeprefix("sha256:"), timeout=min(90, deadline.remaining()))

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fn) for fn in (verify_root, verify_source, fetch_manifest, fetch_lazyfs)]
        for future in futures:
            future.result()

    if sha256_file(manifest_path) != root["manifest_zstd_sha256"]:
        raise RuntimeError("attested root and filesystem manifest digest differ")
    if sha256_file(lazyfs) != root["lazyfs_sha256"]:
        raise RuntimeError("attested root and lazyfs binary digest differ")
    lazyfs.chmod(0o755)
    return root, manifest_path, lazyfs


def add_dir(tar, name, mode=0o755):
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = mode
    tar.addfile(info)


def add_symlink(tar, name, target):
    info = tarfile.TarInfo(name)
    info.type = tarfile.SYMTYPE
    info.linkname = target
    info.mode = 0o777
    tar.addfile(info)


def seed_image(work, lazyfs):
    seed = work / "seed.tar"
    with tarfile.open(seed, "w") as tar:
        for directory in ("usr", "opt", "etc", "var", "work", "tmp", "home", "boot", "media", "mnt", "srv"):
            add_dir(tar, directory)
        add_dir(tar, "root", 0o700)
        for directory in ("run", "var/lib", "var/cache", "var/log"):
            add_dir(tar, directory)
        for directory in ("run/lock", "run/user", "var/tmp"):
            add_dir(tar, directory, 0o1777)
        for name, target in (("bin", "usr/bin"), ("lib", "usr/lib"), ("sbin", "usr/sbin"), ("lib64", "usr/lib64")):
            add_symlink(tar, name, target)
        info = tarfile.TarInfo("init")
        data = lazyfs.read_bytes()
        info.size = len(data)
        info.mode = 0o755
        tar.addfile(info, __import__("io").BytesIO(data))
    image = "proofci-lazyfs-seed:experimental"
    changes = [
        "ENTRYPOINT [\"/init\"]",
        "ENV PATH=/opt/node/bin:/opt/charon/bin:/opt/aeneas:/opt/lean/bin:/opt/cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "ENV RUSTUP_HOME=/opt/rustup",
        "ENV CARGO_HOME=/opt/cargo",
        "ENV PROOFCI_AENEAS_LEAN=/opt/aeneas/backends/lean",
        "ENV PYTHONPATH=/opt/proofci",
        "ENV HOME=/tmp",
        "WORKDIR /work",
    ]
    command = ["docker", "import"]
    for change in changes:
        command += ["--change", change]
    command += [str(seed), image]
    run(command, stdout=subprocess.DEVNULL, timeout=timeout_env("LAZY_SEED_IMAGE_TIMEOUT", 120))
    return image


def cleanup_containers(image, diagnostics):
    try:
        ps = subprocess.run(
            ["docker", "ps", "-aq", "--filter", f"ancestor={image}"],
            check=False, text=True, capture_output=True, timeout=5,
        )
        ids = ps.stdout.split()
        if ids:
            subprocess.run(["docker", "rm", "-f", *ids], check=False, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
        diagnostics.event("container_cleanup", containers_removed=len(ids))
    except (OSError, subprocess.TimeoutExpired) as error:
        diagnostics.event("container_cleanup_failed", error=type(error).__name__)


def stop_mount(mount, mountpoint, diagnostics):
    if mount.poll() is None:
        mount.terminate()
        try:
            mount.wait(timeout=8)
        except subprocess.TimeoutExpired:
            diagnostics.event("mount_terminate_timeout")
            mount.kill()
            try:
                mount.wait(timeout=5)
            except subprocess.TimeoutExpired:
                diagnostics.event("mount_kill_timeout")
    for command in (["sudo", "fusermount3", "-u", str(mountpoint)], ["sudo", "umount", str(mountpoint)]):
        try:
            subprocess.run(command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
    diagnostics.event("teardown_complete", mount_process_running=mount.poll() is None)


def write_timings(work, timings, status, outcome, diagnostics):
    result = {
        "timings_seconds": {k: round(v, 3) for k, v in timings.items()},
        "status": status,
        "outcome": outcome,
    }
    (work / "timings.json").write_text(json.dumps(result, indent=2) + "\n")
    diagnostics.event("timings_written", status=status, outcome=outcome)
    print(json.dumps(result, indent=2), flush=True)


def run_verifier(env, timeout, diagnostics):
    command = [sys.executable, "-u", "scripts/lazy_run.py"]
    print("+", " ".join(command), flush=True)
    process = subprocess.Popen(command, env=env, start_new_session=True)
    try:
        return process.wait(timeout=timeout), "completed"
    except subprocess.TimeoutExpired:
        diagnostics.event("verifier_deadline_exceeded", deadline_seconds=timeout)
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
        return 124, "verifier_timeout"


def main():
    artifact_digest = os.environ["LAZY_ARTIFACT_DIGEST"]
    builder_commit = os.environ["LAZY_BUILDER_COMMIT"]
    source_commit = os.environ.get("PROOFCI_SOURCE_COMMIT", "20a508963653ecd9027119b6bd82e2e2fff553ae")
    started = time.monotonic()
    timings = {}
    work = Path("lazyfs-work").resolve()
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    diagnostics = Diagnostics(work, started)
    diagnostics.event("diagnostics_started")

    status = 2
    outcome = "infrastructure_error"
    mount = None
    mount_log = None
    heartbeat_stop = threading.Event()
    heartbeat = None
    cache = None
    image = None
    try:
        phase_started = time.monotonic()
        diagnostics.phase = "bootstrap"
        diagnostics.event("phase_started")
        global TOKEN
        TOKEN = token()
        root, manifest, lazyfs = bootstrap(work, artifact_digest, builder_commit, source_commit)
        timings["verify_and_fetch_metadata"] = time.monotonic() - phase_started
        diagnostics.event("phase_finished", duration_seconds=round(timings["verify_and_fetch_metadata"], 3))

        phase_started = time.monotonic()
        diagnostics.phase = "mount"
        diagnostics.event("phase_started")
        mountpoint = work / "rootfs"
        cache = work / "cache"
        mountpoint.mkdir()
        cache.mkdir()
        stats = work / "lazyfs-stats.json"
        mount_log = open(work / "mount.log", "wb")
        command = [
            "sudo", "-n", str(lazyfs), "mount", "-repo", REGISTRY_REPO,
            "-manifest-file", str(manifest), "-mountpoint", str(mountpoint),
            "-cache", str(cache), "-stats", str(stats),
            "-workers", os.environ.get("LAZY_WORKERS", "16"),
            "-block", os.environ.get("LAZY_BLOCK_BYTES", str(4 << 20)),
            "-memory-cache", os.environ.get("LAZY_MEMORY_CACHE_BYTES", str(512 << 20)),
        ]
        background = timeout_env("LAZY_BACKGROUND_WORKERS", 0)
        if background:
            command += ["-background-workers", str(background)]
        mount = subprocess.Popen(command, stdout=mount_log, stderr=subprocess.STDOUT)
        heartbeat = threading.Thread(target=diagnostics.heartbeat, args=(cache, mount, heartbeat_stop), daemon=True)
        heartbeat.start()
        ready = cache / ".mounted"
        deadline = time.monotonic() + timeout_env("LAZY_MOUNT_READY_TIMEOUT", 20)
        while not ready.exists() and time.monotonic() < deadline:
            if mount.poll() is not None:
                raise RuntimeError("lazyfs mount exited; see lazyfs-work/mount.log")
            time.sleep(0.05)
        if not ready.exists():
            raise RuntimeError("lazyfs mount did not become ready")
        timings["mount"] = time.monotonic() - phase_started
        diagnostics.event("phase_finished", cache=cache, mount=mount,
                          duration_seconds=round(timings["mount"], 3))

        phase_started = time.monotonic()
        diagnostics.phase = "seed_image"
        diagnostics.event("phase_started", cache=cache, mount=mount)
        image = seed_image(work, lazyfs)
        timings["seed_image"] = time.monotonic() - phase_started
        diagnostics.event("phase_finished", cache=cache, mount=mount,
                          duration_seconds=round(timings["seed_image"], 3))

        diagnostics.phase = "fetch_and_verify"
        diagnostics.event("phase_started", cache=cache, mount=mount)
        env = os.environ.copy()
        env.update({
            "IMAGE": image,
            "IMAGE_DIGEST": root["source_image"],
            "IMAGE_PROVENANCE": "verified",
            "PROOFCI_LAZY_ROOT": str(mountpoint),
            "PROOFCI_POLICY": "base",
            "PYTHONUNBUFFERED": "1",
        })
        phase_started = time.monotonic()
        status, outcome = run_verifier(env, timeout_env("LAZY_VERIFIER_TIMEOUT", 1200), diagnostics)
        timings["fetch_and_verify"] = time.monotonic() - phase_started
        diagnostics.event("phase_finished", cache=cache, mount=mount,
                          duration_seconds=round(timings["fetch_and_verify"], 3),
                          verifier_status=status, verifier_outcome=outcome)
    except Exception as error:
        outcome = "infrastructure_error"
        diagnostics.event("infrastructure_error", error=str(error))
        print(f"::error::lazyfs prototype failed before a verifier verdict: {error}", flush=True)
        status = 2
    finally:
        diagnostics.phase = "teardown"
        diagnostics.event("phase_started", cache=cache, mount=mount)
        heartbeat_stop.set()
        if heartbeat is not None:
            heartbeat.join(timeout=2)
        if image:
            cleanup_containers(image, diagnostics)
        if mount is not None:
            stop_mount(mount, mountpoint, diagnostics)
        if mount_log is not None:
            mount_log.close()
        timings["total"] = time.monotonic() - started
        write_timings(work, timings, status, outcome, diagnostics)
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"::error::lazyfs prototype failed before a verifier verdict: {error}")
        sys.exit(2)
