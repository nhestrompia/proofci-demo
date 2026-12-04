ARG SOURCE=ghcr.io/nhestrompia/proofci-toolchain:df999d43daa1e59fe4ab3d3c47e71d0035266b09
FROM ${SOURCE}
LABEL org.opencontainers.image.title="ProofCI action timing control" \
      org.opencontainers.image.description="Measurement-only relabel of the signed df999d4 toolchain; layer content is unchanged."
