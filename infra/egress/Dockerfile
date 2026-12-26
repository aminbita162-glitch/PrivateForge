# Egress gateway (C1.1): Squid, CONNECT-only, basic auth, single allowed domain.
# Base pinned by digest (infra/IMAGES.lock, name "debian"); runs as the Debian
# "proxy" user (13:13). The root filesystem is read-only at runtime; writable
# paths are tmpfs (/var/run/squid, /var/spool/squid, /tmp) and the log volume.
# Only the stage "packages" has a network (ADD-13).
FROM debian:trixie-20261123-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS packages
RUN mkdir -p /debs/partial \
 && apt-get update \
 && apt-get install -y --no-install-recommends --download-only -o Dir::Cache::archives=/debs squid

FROM debian:trixie-20261123-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN --network=none --mount=type=bind,from=packages,source=/debs,target=/debs \
    apt-get install -y --no-install-recommends /debs/*.deb \
 && rm -rf /etc/squid/conf.d \
 && install -d -o 13 -g 13 -m 0750 /var/log/squid /var/run/squid /var/spool/squid \
 && test -x /usr/lib/squid/basic_ncsa_auth
COPY squid.conf /etc/squid/squid.conf
USER 13:13
EXPOSE 3128
ENTRYPOINT ["/usr/sbin/squid", "-N", "-f", "/etc/squid/squid.conf"]
