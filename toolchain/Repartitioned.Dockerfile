ARG SOURCE=ghcr.io/nhestrompia/proofci-toolchain:df999d43daa1e59fe4ab3d3c47e71d0035266b09
FROM ${SOURCE} AS repart
USER root
COPY toolchain/repartition.py /tmp/repartition.py
RUN python3 /tmp/repartition.py /opt /parts 8 && rm /tmp/repartition.py

FROM debian:trixie-slim@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4
COPY --from=repart /etc /etc
COPY --from=repart /usr /usr
COPY --from=repart /var /var
COPY --from=repart /parts/0/ /
COPY --from=repart /parts/1/ /
COPY --from=repart /parts/2/ /
COPY --from=repart /parts/3/ /
COPY --from=repart /parts/4/ /
COPY --from=repart /parts/5/ /
COPY --from=repart /parts/6/ /
COPY --from=repart /parts/7/ /
RUN mkdir -p /run/user /tmp/proofci-dev /work \
 && chmod 1777 /run/user /tmp/proofci-dev /tmp \
 && chown 1000:1000 /work
ENV PATH=/opt/node/bin:/opt/charon/bin:/opt/aeneas:/opt/lean/bin:/opt/cargo/bin:/usr/local/bin:/usr/bin:/bin \
    RUSTUP_HOME=/opt/rustup \
    CARGO_HOME=/opt/cargo \
    PROOFCI_AENEAS_LEAN=/opt/aeneas/backends/lean \
    PYTHONPATH=/opt/proofci \
    HOME=/tmp
LABEL org.opencontainers.image.source=https://github.com/nhestrompia/proofci
USER 1000:1000
WORKDIR /work
ENTRYPOINT ["python3", "-m", "proofci"]
