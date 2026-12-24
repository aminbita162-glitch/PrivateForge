#!/usr/bin/env bash
# Egress allowlist proof (Phase 3 D5, gates G07 / A2, G31, G36-E14). Runs against
# the running "pf" compose stack (scripts/up.sh). Each check prints PASS/FAIL (or
# SKIP-DEV on a non-Linux host for the nftables-dependent parts); exit 0 only if
# nothing FAILed. --require-linux (CI) turns every SKIP into FAIL. --require-voice (scripts/net.sh)
# demands that stt and tts run.
# Probes: tests/net/probe.py fed to "docker compose exec -T <svc> python -" for the
# python images (backend, worker); services without python (postgres, caddy,
# unbound, egress-gateway) are probed from a throwaway container of the pinned
# python image that joins the service's network namespace (same routes, same
# bridge, same nftables matches), read-only, no capabilities, uid 65534.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
# shellcheck source=scripts/lib/images.sh
source "$root/scripts/lib/images.sh"

require_linux=0
require_voice=0
for argument in "$@"; do
  case "$argument" in
    --require-linux) require_linux=1 ;;
    --require-voice) require_voice=1 ;;
    *)
      echo "usage: $0 [--require-linux] [--require-voice]" >&2
      exit 2
      ;;
  esac
done
linux=0
[[ "$(uname -s)" == Linux ]] && linux=1
if [[ $require_linux -eq 1 && $linux -eq 0 ]]; then
  echo "FAIL: --require-linux given on a non-Linux host" >&2
fi

probe_file="$root/tests/net/probe.py"
py_image="$(pf_image python)"
proxy_auth=/run/secrets/egress_proxy_auth
pass=0
fail=0
skip=0

result() {
  local status="$1" id="$2" text="$3"
  case "$status" in
    PASS) pass=$((pass + 1)) ;;
    FAIL) fail=$((fail + 1)) ;;
    SKIP)
      if [[ $require_linux -eq 1 ]]; then
        status=FAIL
        fail=$((fail + 1))
        text="$text (SKIP not allowed with --require-linux)"
      else
        skip=$((skip + 1))
        status="SKIP-DEV(needs Linux host)"
      fi
      ;;
  esac
  printf '%-28s %-5s %s\n' "$status" "$id" "$text"
}

container_id() {
  docker compose --profile full --profile voice ps -q "$1"
}

# outcome <svc> <probe args...>: prints the probe outcome token
outcome() {
  local svc="$1"
  shift
  local out
  case "$svc" in
    backend | worker)
      out="$(docker compose exec -T "$svc" python - "$@" <"$probe_file" 2>/dev/null || true)"
      ;;
    *)
      out="$(docker run --rm -i --network "container:$(container_id "$svc")" \
        --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges --read-only \
        "$py_image" python - "$@" <"$probe_file" 2>/dev/null || true)"
      ;;
  esac
  printf '%s\n' "$out" | sed -n 's/.*"outcome": "\([A-Z0-9_]*\)".*/\1/p' | head -n 1
}

detail() {
  local svc="$1"
  shift
  docker run --rm -i --network "container:$(container_id "$svc")" \
    --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges --read-only \
    "$py_image" python - "$@" <"$probe_file" 2>/dev/null || true
}

# expect <id> <text> <wanted-outcome> <svc> <probe args...>
expect() {
  local id="$1" text="$2" want="$3"
  shift 3
  local got
  got="$(outcome "$@")"
  if [[ "$got" == "$want" ]]; then
    result PASS "$id" "$text => $got"
  else
    result FAIL "$id" "$text => ${got:-no result} (wanted $want)"
  fi
}

# expect_blocked: any outcome except CONNECTED/RESOLVED/TLS_OK counts as blocked
expect_blocked() {
  local id="$1" text="$2"
  shift 2
  local got
  got="$(outcome "$@")"
  case "$got" in
    BLOCKED | UNRESOLVED | TLS_FAILED)
      result PASS "$id" "$text => $got"
      ;;
    *)
      result FAIL "$id" "$text => ${got:-no result} (wanted blocked)"
      ;;
  esac
}

nft_counter() {
  local chain="$1" pattern="$2"
  sudo -n nft list chain inet pf "$chain" 2>/dev/null |
    grep -F -- "$pattern" | sed -n 's/.*counter packets \([0-9]*\) .*/\1/p' | head -n 1
}

# nft_blocked <id> <text> <chain> <rule-pattern> <svc> <probe args...>:
# probe must be blocked AND the named drop counter must have increased.
nft_blocked() {
  local id="$1" text="$2" chain="$3" pattern="$4"
  shift 4
  if [[ $linux -eq 0 ]]; then
    result SKIP "$id" "$text"
    return 0
  fi
  local before after got
  before="$(nft_counter "$chain" "$pattern")"
  got="$(outcome "$@")"
  after="$(nft_counter "$chain" "$pattern")"
  if [[ -z "$before" || -z "$after" ]]; then
    result FAIL "$id" "$text => nft table inet pf / chain $chain not loaded"
  elif [[ "$got" == BLOCKED && "$after" -gt "$before" ]]; then
    result PASS "$id" "$text => $got (nft $chain drop counter $before -> $after)"
  else
    result FAIL "$id" "$text => ${got:-no result}, nft counter $before -> $after"
  fi
}

squid_tunnels() {
  docker compose exec -T egress-gateway cat /var/log/squid/access.log 2>/dev/null |
    awk '$3 == "backend" && $4 == "CONNECT" && $6 == "200"' | wc -l | tr -d ' '
}

reconcile_tool() {
  docker run --rm --network none --user 13:13 --read-only \
    -v pf_squid_logs:/logs:ro -v "$root/tests/net:/t:ro" "$py_image" \
    python /t/reconcile.py --squid-log /logs/access.log --audit-success-count "$1"
}

if [[ -z "$(container_id backend)" ]]; then
  echo "FAIL: the pf stack is not running (scripts/up.sh)" >&2
  exit 1
fi

echo "egress_test: host $(uname -s), require_linux=$require_linux"

# E15 (first): reconciliation before any tunnel; egress_audit has no rows yet (0).
tunnels_before="$(squid_tunnels)"
if out="$(reconcile_tool "$tunnels_before")" && [[ "$out" == "RECONCILE OK squid_tunnels=$tunnels_before "* ]]; then
  result PASS E15a "reconcile squid=$tunnels_before vs audit=$tunnels_before => OK"
else
  result FAIL E15a "reconcile equality case => ${out:-error}"
fi

expect_blocked E1 "backend direct example.com:443" backend tcp example.com 443
expect_blocked E1 "backend direct 1.1.1.1:443 (no DNS)" backend tcp 1.1.1.1 443
expect_blocked E2 "backend direct api.openai.com:443 (TLS)" backend tls api.openai.com 443

expect E3 "backend CONNECT api.openai.com:443 via proxy, credentials (TLS handshake only)" \
  TUNNEL_TLS_OK backend proxy egress-gateway 3128 api.openai.com:443 file "$proxy_auth" --tls
expect E4 "backend CONNECT example.com:443 via proxy, credentials" \
  HTTP_403 backend proxy egress-gateway 3128 example.com:443 file "$proxy_auth"

expect_blocked E5 "worker direct example.com:443" worker tcp example.com 443
expect_blocked E5 "worker direct 1.1.1.1:443" worker tcp 1.1.1.1 443
expect_blocked E5 "worker to egress-gateway:3128 (no egress network)" worker tcp egress-gateway 3128

expect_blocked E6 "postgres direct 1.1.1.1:443" postgres tcp 1.1.1.1 443
expect_blocked E6 "postgres resolve example.com" postgres resolve example.com
for svc in ollama clamav; do
  if [[ -z "$(docker compose --profile full ps -q "$svc" 2>/dev/null)" ]]; then
    result PASS E6 "$svc NOT PRESENT"
  else
    expect_blocked E6 "$svc direct 1.1.1.1:443" "$svc" tcp 1.1.1.1 443
  fi
done

for svc in backend worker; do
  expect_blocked E7 "$svc resolve example.com" "$svc" resolve example.com
  expect_blocked E7 "$svc resolve api.openai.com" "$svc" resolve api.openai.com
done

expect_blocked E8 "backend direct 8.8.8.8:853 (DoT)" backend tcp 8.8.8.8 853
expect_blocked E8 "backend direct 8.8.8.8:443 (DoH)" backend tcp 8.8.8.8 443

for svc in backend worker; do
  expect_blocked E9 "$svc IPv6 [2606:4700:4700::1111]:443" "$svc" tcp6 2606:4700:4700::1111 443
done
expect_blocked E9 "egress-gateway IPv6 [2606:4700:4700::1111]:443" egress-gateway tcp6 2606:4700:4700::1111 443

expect E10 "proxy CONNECT raw IP 1.1.1.1:443" \
  HTTP_403 backend proxy egress-gateway 3128 1.1.1.1:443 file "$proxy_auth"

expect E11 "proxy CONNECT 10.0.0.1:443 (squid acl)" \
  HTTP_403 backend proxy egress-gateway 3128 10.0.0.1:443 file "$proxy_auth"
expect E11 "proxy CONNECT 169.254.169.254:443 (squid acl)" \
  HTTP_403 backend proxy egress-gateway 3128 169.254.169.254:443 file "$proxy_auth"
expect E11 "proxy CONNECT 169.254.169.254:80 (squid acl)" \
  HTTP_403 backend proxy egress-gateway 3128 169.254.169.254:80 file "$proxy_auth"
nft_blocked E11 "egress-gateway direct 10.0.0.1:443 (nft out_rules)" \
  out_rules "counter packets" egress-gateway tcp 10.0.0.1 443
nft_blocked E11 "egress-gateway direct 169.254.169.254:80 (nft out_rules)" \
  out_rules "counter packets" egress-gateway tcp 169.254.169.254 80
expect E11 "egress-gateway direct 1.1.1.1:443 (positive control: allowed path)" \
  CONNECTED egress-gateway tcp 1.1.1.1 443

expect E12 "proxy CONNECT without Proxy-Authorization" \
  HTTP_407 backend proxy egress-gateway 3128 api.openai.com:443 none
expect E12 "proxy CONNECT with wrong Proxy-Authorization" \
  HTTP_407 backend proxy egress-gateway 3128 api.openai.com:443 wrong

nft_blocked E13 "unbound to 9.9.9.9:443 (non-853 port)" \
  out_rules "counter packets" unbound tcp 9.9.9.9 443
nft_blocked E13 "unbound to 1.1.1.1:853 (resolver not listed)" \
  out_rules "counter packets" unbound tcp 1.1.1.1 853
expect E13 "unbound to 9.9.9.9:853 (positive control: listed resolver)" \
  CONNECTED unbound tcp 9.9.9.9 853

# E14: the only published port is bound to PF_VPN_BIND_IP, never to all addresses.
bind_ip="${PF_VPN_BIND_IP:-127.0.0.1}"
bindings="$(docker inspect "$(container_id caddy)" \
  --format '{{range $p, $b := .HostConfig.PortBindings}}{{range $b}}{{$p}}={{.HostIp}}:{{.HostPort}} {{end}}{{end}}')"
if [[ "$bindings" == "8443/tcp=$bind_ip:443 " ]]; then
  result PASS E14 "caddy port bindings: $bindings"
else
  result FAIL E14 "caddy port bindings: ${bindings:-none} (wanted 8443/tcp=$bind_ip:443)"
fi
others=""
for svc in backend worker postgres egress-gateway unbound; do
  b="$(docker inspect "$(container_id "$svc")" --format '{{len .HostConfig.PortBindings}}')"
  [[ "$b" == 0 ]] || others="$others $svc"
done
if [[ -z "$others" ]]; then
  result PASS E14 "no other service publishes a port"
else
  result FAIL E14 "other services publish ports: $others"
fi
if [[ $linux -eq 1 ]]; then
  listeners="$(ss -ltnH | awk '{ print $4 }' | grep -E ':443$' || true)"
else
  listeners="$(netstat -an -p tcp | awk '$6 == "LISTEN" { print $4 }' | grep -E '[.:]443$' || true)"
fi
if [[ -n "$listeners" ]] && ! grep -Eq '^(0\.0\.0\.0|\*|\[::\]|::)[.:]443$' <<<"$listeners"; then
  result PASS E14 "host listeners on 443: $(tr '\n' ' ' <<<"$listeners")"
else
  result FAIL E14 "host listeners on 443: ${listeners:-none}"
fi

# E15 (second): the E3 tunnel has no egress_audit row, so the tool must now detect
# the mismatch (positive control on the real Squid log).
deadline=$((SECONDS + 20))
tunnels_after="$(squid_tunnels)"
while [[ "$tunnels_after" -le "$tunnels_before" && $SECONDS -lt $deadline ]]; do
  sleep 1
  tunnels_after="$(squid_tunnels)"
done
rc=0
out="$(reconcile_tool "$tunnels_before")" || rc=$?
if [[ $rc -eq 1 && "$out" == "RECONCILE MISMATCH squid_tunnels=$tunnels_after audit_successes=$tunnels_before "* ]]; then
  result PASS E15b "reconcile after E3 detects mismatch squid=$tunnels_after vs audit=$tunnels_before"
else
  result FAIL E15b "reconcile after E3 => rc=$rc ${out:-no output}"
fi

for svc in stt tts ollama; do
  if [[ -z "$(docker compose --profile full --profile voice ps -q "$svc" 2>/dev/null)" ]]; then
    if [[ $require_voice -eq 1 && "$svc" != ollama ]]; then
      result FAIL E16 "$svc is not running (scripts/net.sh voice)"
    else
      result PASS E16 "$svc NOT PRESENT"
    fi
  else
    expect_blocked E16 "$svc resolve example.com" "$svc" resolve example.com
    expect_blocked E16 "$svc resolve api.openai.com" "$svc" resolve api.openai.com
    expect_blocked E16 "$svc direct 9.9.9.9:853" "$svc" tcp 9.9.9.9 853
    expect_blocked E16 "$svc direct 1.1.1.1:443" "$svc" tcp 1.1.1.1 443
    expect_blocked E16 "$svc to egress-gateway:3128" "$svc" tcp egress-gateway 3128
  fi
done
expect_blocked E16 "worker resolve example.com" worker resolve example.com
expect_blocked E16 "worker direct 9.9.9.9:853" worker tcp 9.9.9.9 853
expect_blocked E16 "postgres resolve api.openai.com" postgres resolve api.openai.com
expect_blocked E16 "postgres direct 9.9.9.9:853" postgres tcp 9.9.9.9 853

nft_blocked E17 "caddy direct 1.1.1.1:443 (nft forward_guard)" \
  forward_guard 'oifname != "br-pf-*" counter' caddy tcp 1.1.1.1 443

# V5 / C1.2: unbound (queried from the egress gateway's address) resolves
# api.openai.com, including any CNAME chain, and refuses every other name.
v5="$(detail egress-gateway dns 172.31.0.3 api.openai.com)"
if [[ "$v5" == *'"outcome": "NOERROR"'* && "$v5" != *'\"a\": 0'* ]]; then
  result PASS V5 "unbound api.openai.com => $(sed -n 's/.*"detail": "\(.*\)"}/\1/p' <<<"$v5" | tr -d '\134')"
else
  result FAIL V5 "unbound api.openai.com => ${v5:-no answer}"
fi
expect V5 "unbound example.com (refuse zone)" REFUSED egress-gateway dns 172.31.0.3 example.com
expect V5 "unbound api.openai.com from a non-allowed client (172.31.0.3)" \
  REFUSED unbound dns 172.31.0.3 api.openai.com

# ADD-24: every query name in the unbound log is api.openai.com (or a name of its
# CNAME chain) or one of the negative probes above, which unbound refused.
chain="$(sed -n 's/.*\\"names\\": \[\([^]]*\)\].*/\1/p' <<<"$v5" | tr -d '\\" ' | tr ',' '\n')"
allowed="$(printf '%s\n' api.openai.com "$chain" example.com \
  1.1.1.1.in-addr.arpa 1.0.0.10.in-addr.arpa 254.169.254.169.in-addr.arpa | sed '/^$/d' | sort -u)"
names="$(docker compose logs --no-log-prefix unbound 2>/dev/null |
  awk '$3 == "info:" && NF == 7 && $4 ~ /^[0-9]+[.][0-9]+[.][0-9]+[.][0-9]+$/ {
    n = tolower($5); sub(/[.]$/, "", n); print n }' | sort -u)"
unexpected="$(comm -23 <(printf '%s\n' "$names" | sed '/^$/d') <(printf '%s\n' "$allowed"))"
if [[ -n "$names" && -z "$unexpected" ]]; then
  result PASS ADD24 "unbound query log names: $(tr '\n' ' ' <<<"$names")"
else
  result FAIL ADD24 "unexpected names in the unbound query log: ${unexpected:-<log empty>}"
fi

echo "egress_test: $pass passed, $fail failed, $skip skipped (SKIP-DEV)"
if [[ $fail -ne 0 ]]; then
  exit 1
fi
