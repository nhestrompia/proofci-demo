#!/usr/bin/env python3
"""Bootstrap and run the experimental authenticated lazy verifier filesystem.

This is measurement-only prototype code. Corrupt or missing filesystem content
fails closed: there is no fixture-derived allowlist and no production fallback.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "nhestrompia/proofci-toolchain"
REGISTRY_REPO = "nhestrompia/proofci-toolchain"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"


def run(command, **kwargs):
    shown = [str(x).replace("Bearer " + TOKEN, "Bearer REDACTED") if "TOKEN" in globals() else str(x) for x in command]
    print("+", " ".join(shown), flush=True)
    return subprocess.run(command, check=True, **kwargs)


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


def fetch(url, output, expected_sha256=None, accept=None, range_header=None):
    command = ["curl", "-fsSL", "--retry", "3", "-o", str(output), "-H", f"Authorization: Bearer {TOKEN}"]
    if accept:
        command += ["-H", f"Accept: {accept}"]
    if range_header:
        command += ["-H", f"Range: {range_header}"]
    command.append(url)
    run(command, stdout=subprocess.DEVNULL)
    if expected_sha256 and sha256_file(output) != expected_sha256:
        raise RuntimeError(f"digest mismatch fetching {url}")
    return output


def bootstrap(work, artifact_digest, builder_commit, source_commit):
    manifest_url = f"https://ghcr.io/v2/{REGISTRY_REPO}/manifests/{artifact_digest}"
    artifact_manifest = work / "oci-manifest.json"
    fetch(manifest_url, artifact_manifest, artifact_digest.removeprefix("sha256:"), accept=OCI_MANIFEST)
    layers = json.loads(artifact_manifest.read_text())["layers"]
    by_title = {layer.get("annotations", {}).get("org.opencontainers.image.title"): layer for layer in layers}
    for title in ("root.json", "manifest.json.zst", "lazyfs", "pack.bin"):
        if title not in by_title:
            raise RuntimeError(f"lazyfs artifact is missing {title}")

    root_path = work / "root.json"
    root_desc = by_title["root.json"]
    fetch(f"https://ghcr.io/v2/{REGISTRY_REPO}/blobs/{root_desc['digest']}", root_path,
          root_desc["digest"].removeprefix("sha256:"))
    env = os.environ.copy()
    run([
        "gh", "attestation", "verify", str(root_path), "--repo", "nhestrompia/proofci",
        "--signer-workflow", "nhestrompia/proofci/.github/workflows/lazyfs-artifact.yml",
        "--source-ref", "refs/heads/t3/trace-cold-consumer-ci",
        "--source-digest", builder_commit,
    ], env=env, stdout=subprocess.DEVNULL)
    root = json.loads(root_path.read_text())
    if root.get("schema") != "proofci-lazyfs-root-v1":
        raise RuntimeError("unexpected lazyfs root schema")

    # Match the production action's signed-provenance check for the source image.
    run([
        "gh", "attestation", "verify", f"oci://{root['source_image']}", "--repo", "nhestrompia/proofci",
        "--signer-workflow", "nhestrompia/proofci/.github/workflows/ci.yml",
        "--source-ref", "refs/heads/main", "--source-digest", source_commit,
    ], stdout=subprocess.DEVNULL)

    manifest_path = work / "manifest.json.zst"
    man_desc = by_title["manifest.json.zst"]
    fetch(f"https://ghcr.io/v2/{REGISTRY_REPO}/blobs/{man_desc['digest']}", manifest_path,
          man_desc["digest"].removeprefix("sha256:"))
    if sha256_file(manifest_path) != root["manifest_zstd_sha256"]:
        raise RuntimeError("attested root and filesystem manifest digest differ")

    lazyfs = work / "lazyfs"
    bin_desc = by_title["lazyfs"]
    fetch(f"https://ghcr.io/v2/{REGISTRY_REPO}/blobs/{bin_desc['digest']}", lazyfs,
          bin_desc["digest"].removeprefix("sha256:"))
    if sha256_file(lazyfs) != root["lazyfs_sha256"]:
        raise RuntimeError("attested root and lazyfs binary digest differ")
    lazyfs.chmod(0o755)
    return root, manifest_path, lazyfs


def add_dir(tar, name):
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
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
        for directory in ("usr", "opt", "etc", "var", "work", "tmp"):
            add_dir(tar, directory)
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
    run(command, stdout=subprocess.DEVNULL)
    return image


def main():
    artifact_digest = os.environ["LAZY_ARTIFACT_DIGEST"]
    builder_commit = os.environ["LAZY_BUILDER_COMMIT"]
    source_commit = os.environ.get("PROOFCI_SOURCE_COMMIT", "20a508963653ecd9027119b6bd82e2e2fff553ae")
    started = time.monotonic()
    phase = time.monotonic()
    timings = {}
    work = Path("lazyfs-work").resolve()
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()

    global TOKEN
    TOKEN = token()
    root, manifest, lazyfs = bootstrap(work, artifact_digest, builder_commit, source_commit)
    timings["verify_and_fetch_metadata"] = time.monotonic() - phase

    phase = time.monotonic()
    mountpoint = work / "rootfs"
    cache = work / "cache"
    mountpoint.mkdir()
    cache.mkdir()
    stats = work / "lazyfs-stats.json"
    mount_log = open(work / "mount.log", "wb")
    mount = subprocess.Popen([
        "sudo", str(lazyfs), "mount", "-repo", REGISTRY_REPO,
        "-manifest-file", str(manifest), "-mountpoint", str(mountpoint),
        "-cache", str(cache), "-stats", str(stats), "-workers", "16",
    ], stdout=mount_log, stderr=subprocess.STDOUT)
    ready = cache / ".mounted"
    deadline = time.monotonic() + 20
    while not ready.exists() and time.monotonic() < deadline:
        if mount.poll() is not None:
            raise RuntimeError("lazyfs mount exited; see lazyfs-work/mount.log")
        time.sleep(0.05)
    if not ready.exists():
        raise RuntimeError("lazyfs mount did not become ready")
    timings["mount"] = time.monotonic() - phase

    status = 2
    try:
        phase = time.monotonic()
        image = seed_image(work, lazyfs)
        timings["seed_image"] = time.monotonic() - phase
        env = os.environ.copy()
        env.update({
            "IMAGE": image,
            "IMAGE_DIGEST": root["source_image"],
            "IMAGE_PROVENANCE": "verified",
            "PROOFCI_LAZY_ROOT": str(mountpoint),
            "PROOFCI_POLICY": "base",
        })
        phase = time.monotonic()
        status = subprocess.run([sys.executable, "scripts/lazy_run.py"], env=env).returncode
        timings["fetch_and_verify"] = time.monotonic() - phase
    finally:
        if mount.poll() is None:
            mount.terminate()
            try:
                mount.wait(timeout=10)
            except subprocess.TimeoutExpired:
                mount.kill()
        mount_log.close()
    timings["total"] = time.monotonic() - started
    result = {"timings_seconds": {k: round(v, 3) for k, v in timings.items()}, "status": status}
    (work / "timings.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2), flush=True)
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"::error::lazyfs prototype failed before a verifier verdict: {error}")
        sys.exit(2)
