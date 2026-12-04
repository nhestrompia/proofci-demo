# Measurement build of language-specific toolchain runtime closures. It repacks
# the signed production image's already-built artifacts without discarding any
# artifact the selected language can execute or validate.
ARG SOURCE=ghcr.io/nhestrompia/proofci-toolchain:81a01741cd0b972171fd76582b6ec76a01cd3102
ARG DEBIAN=debian:trixie-slim@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4

FROM ${SOURCE} AS source

FROM ${DEBIAN} AS base
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git zstd xz-utils \
      gcc libc6-dev libgmp10 python3 python3-yaml bubblewrap \
 && rm -rf /var/lib/apt/lists/*

# Shared proof-checking closure: system runtime, Lean/Lake/nanoda, the Aeneas
# Lean library and its pinned Mathlib proof artifacts, ProofCI, and the exact
# prebuilt runtime proof terms used by merged main. This deliberately includes
# .olean.private files and the comparator's external-kernel dependencies.
FROM base AS common
ENV RUSTUP_HOME=/opt/rustup CARGO_HOME=/opt/cargo \
    PATH=/opt/node/bin:/opt/charon/bin:/opt/aeneas:/opt/lean/bin:/opt/cargo/bin:/usr/local/bin:/usr/bin:/bin \
    PROOFCI_AENEAS_LEAN=/opt/aeneas/backends/lean PYTHONPATH=/opt/proofci
COPY --from=source /opt/lean /opt/lean
COPY --from=source /opt/aeneas/backends/lean /opt/aeneas/backends/lean
COPY --from=source /opt/proofci/proofci /opt/proofci/proofci
COPY --from=source /opt/proofci/action /opt/proofci/action
COPY --from=source /opt/proofci/lean-runtime-cache /opt/proofci/lean-runtime-cache
RUN mkdir -p /run/user /tmp/proofci-dev && chmod 1777 /run/user /tmp/proofci-dev
ENV HOME=/tmp

FROM common AS rust
COPY --from=source /opt/rustup /opt/rustup
COPY --from=source /opt/cargo /opt/cargo
COPY --from=source /opt/charon /opt/charon
COPY --from=source /opt/aeneas/aeneas /opt/aeneas/aeneas
# assemble() copies this runtime model even for Rust. The compiled TypeScript
# bridge and Node runtime are not part of the Rust closure.
COPY --from=source /opt/proofci/spike/core/F64.lean /opt/proofci/spike/core/F64.lean
USER 1000:1000
WORKDIR /work
ENTRYPOINT ["python3", "-m", "proofci"]

FROM common AS typescript
COPY --from=source /opt/node /opt/node
COPY --from=source /opt/proofci/typescript /opt/proofci/typescript
COPY --from=source /opt/proofci/spike /opt/proofci/spike
USER 1000:1000
WORKDIR /work
ENTRYPOINT ["python3", "-m", "proofci"]

# The fallback keeps every file in the signed production runtime closure,
# including files only needed for mixed or unknown inputs.
FROM common AS full
COPY --from=source /opt/rustup /opt/rustup
COPY --from=source /opt/cargo /opt/cargo
COPY --from=source /opt/charon /opt/charon
COPY --from=source /opt/aeneas/aeneas /opt/aeneas/aeneas
COPY --from=source /opt/aeneas/charon /opt/aeneas/charon
COPY --from=source /opt/aeneas/charon-driver /opt/aeneas/charon-driver
COPY --from=source /opt/aeneas/rust-toolchain /opt/aeneas/rust-toolchain
COPY --from=source /opt/node /opt/node
COPY --from=source /opt/proofci/typescript /opt/proofci/typescript
COPY --from=source /opt/proofci/spike /opt/proofci/spike
USER 1000:1000
WORKDIR /work
ENTRYPOINT ["python3", "-m", "proofci"]
