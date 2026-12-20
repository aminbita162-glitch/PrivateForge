# Resolver for the egress gateway only (C1.2): DNS over TLS upstream, refuse zone.
# Base pinned by digest (infra/IMAGES.lock, name "debian"); runs as 101:102 with
# no privilege drop inside unbound (username ""). Port 53 is bound through the
# namespaced sysctl net.ipv4.ip_unprivileged_port_start=0 set in compose (DEV-14).
FROM debian:trixie-20261123-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN apt-get update \
 && apt-get install -y --no-install-recommends unbound ca-certificates \
 && rm -rf /var/lib/apt/lists/* /etc/unbound/unbound.conf.d
COPY unbound.conf /etc/unbound/unbound.conf
USER 101:102
EXPOSE 53/udp 53/tcp
ENTRYPOINT ["/usr/sbin/unbound", "-d", "-c", "/etc/unbound/unbound.conf"]
