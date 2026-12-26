# Resolver for the egress gateway only (C1.2): DNS over TLS upstream, refuse zone.
# Base pinned by digest (infra/IMAGES.lock, name "debian"); runs as 101:102 with
# no privilege drop inside unbound (username ""). Port 53 is bound through the
# namespaced sysctl net.ipv4.ip_unprivileged_port_start=0 set in compose (DEV-14).
# Only the stage "packages" has a network (ADD-13).
FROM debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS packages
RUN mkdir -p /debs/partial \
 && apt-get update \
 && apt-get install -y --no-install-recommends --download-only -o Dir::Cache::archives=/debs unbound ca-certificates

FROM debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN --network=none --mount=type=bind,from=packages,source=/debs,target=/debs \
    apt-get install -y --no-install-recommends /debs/*.deb \
 && rm -rf /etc/unbound/unbound.conf.d
COPY unbound.conf /etc/unbound/unbound.conf
USER 101:102
EXPOSE 53/udp 53/tcp
ENTRYPOINT ["/usr/sbin/unbound", "-d", "-c", "/etc/unbound/unbound.conf"]
