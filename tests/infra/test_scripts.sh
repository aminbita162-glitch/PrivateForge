#!/usr/bin/env bash
# Self-tests of the Phase 3 infrastructure scripts (no docker, no network):
# render_secrets.sh, gen_certs.sh, preflight_net.sh, render_nft.sh. Each guard is
# exercised with a passing case and a planted violation. Needs bash, openssl,
# htpasswd. On Linux the secret group is the caller's own primary group
# (PF_SECRETS_GID) so the chgrp path runs without root.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/pf-infra-selftest.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
export PF_SECRETS_GID
PF_SECRETS_GID="$(id -g)"

passed=0
failed=0
ok() {
  echo "ok   - $1"
  passed=$((passed + 1))
}
bad() {
  echo "FAIL - $1"
  failed=$((failed + 1))
}
expect_rc() { # expect_rc <want: 0|nonzero> <name> <cmd...>
  local want="$1" name="$2" rc=0
  shift 2
  "$@" >"$tmp/out.txt" 2>&1 || rc=$?
  if { [[ "$want" == 0 && $rc -eq 0 ]]; } || { [[ "$want" == nonzero && $rc -ne 0 ]]; }; then
    ok "$name"
  else
    bad "$name (rc=$rc)"
    sed 's/^/       /' "$tmp/out.txt"
  fi
}
mode_of() {
  if [[ "$(uname -s)" == Linux ]]; then stat -c '%a' "$1"; else stat -f '%Lp' "$1"; fi
}
group_of() {
  if [[ "$(uname -s)" == Linux ]]; then stat -c '%g' "$1"; else stat -f '%g' "$1"; fi
}

# --- render_secrets.sh -------------------------------------------------------
sec="$tmp/secrets"
expect_rc 0 "render_secrets: first run generates" scripts/render_secrets.sh --dir "$sec"
cp "$tmp/out.txt" "$tmp/render.out"
names=(openai_api_key kek_keyfile db_password egress_proxy_auth egress_proxy_passwd pepper)
all_present=yes
for n in "${names[@]}"; do
  [[ -f "$sec/$n" ]] || all_present=no
done
if [[ "$all_present" == yes ]]; then ok "render_secrets: all six files exist"; else bad "render_secrets: files missing"; fi
modes_ok=yes
for n in "${names[@]}"; do
  [[ "$(mode_of "$sec/$n")" == 440 ]] || modes_ok=no
  if [[ "$(uname -s)" == Linux && "$(group_of "$sec/$n")" != "$PF_SECRETS_GID" ]]; then modes_ok=no; fi
done
if [[ "$modes_ok" == yes ]]; then ok "render_secrets: mode 0440 (and group on Linux)"; else bad "render_secrets: wrong mode/group"; fi
if [[ "$(wc -c <"$sec/kek_keyfile" | tr -d ' ')" == 32 && "$(wc -c <"$sec/pepper" | tr -d ' ')" == 32 ]]; then ok "render_secrets: kek_keyfile and pepper are 32 raw bytes"; else bad "render_secrets: binary key sizes"; fi
if [[ ! -s "$sec/openai_api_key" ]]; then ok "render_secrets: openai_api_key placeholder is empty in DEV"; else bad "render_secrets: openai_api_key not empty"; fi
if grep -Eq "^backend:[\$]2[aby][\$]10[\$].{53}\$" "$sec/egress_proxy_passwd"; then ok "render_secrets: egress_proxy_passwd is a bcrypt htpasswd line for user backend"; else bad "render_secrets: htpasswd line format"; fi
pw="$(cut -d: -f2- "$sec/egress_proxy_auth")"
if [[ "$(cut -d: -f1 "$sec/egress_proxy_auth")" == backend && ${#pw} -eq 64 ]]; then ok "render_secrets: egress_proxy_auth is backend:<64 hex>"; else bad "render_secrets: egress_proxy_auth format"; fi
leak=no
for v in "$pw" "$(cat "$sec/db_password")"; do
  if grep -qF -f <(printf '%s\n' "$v") "$tmp/render.out"; then leak=yes; fi
done
if [[ "$leak" == no ]]; then ok "render_secrets: output never contains a secret value"; else bad "render_secrets: value printed"; fi
if [[ "$(cat "$sec/db_password")" != "$pw" ]]; then ok "render_secrets: values are independent"; else bad "render_secrets: reused value"; fi
before="$(cat "$sec"/* | openssl dgst -sha256)"
expect_rc nonzero "render_secrets: refuses to overwrite" scripts/render_secrets.sh --dir "$sec"
if [[ "$(cat "$sec"/* | openssl dgst -sha256)" == "$before" ]]; then ok "render_secrets: refusal changed nothing"; else bad "render_secrets: files changed on refusal"; fi
partial="$tmp/partial"
mkdir -p "$partial"
: >"$partial/pepper"
expect_rc nonzero "render_secrets: refuses when any single file exists" scripts/render_secrets.sh --dir "$partial"
if [[ ! -e "$partial/db_password" ]]; then ok "render_secrets: partial refusal wrote nothing"; else bad "render_secrets: wrote on partial"; fi
expect_rc nonzero "render_secrets: non-numeric PF_SECRETS_GID rejected" \
  env PF_SECRETS_GID=staff scripts/render_secrets.sh --dir "$tmp/gid"

# sops source: a stub "sops" (same CLI shape) serves values from a plain JSON file.
stub="$tmp/stubbin"
mkdir -p "$stub"
cat >"$stub/sops" <<'EOF'
#!/usr/bin/env bash
# test stub: sops --decrypt --extract '["key"]' <file>
key="$(sed -n 's/^\["\(.*\)"\]$/\1/p' <<<"$3")"
sed -n "s/^$key=//p" "$4" | tr -d '\n'
EOF
chmod +x "$stub/sops"
kek_b64="$(head -c 32 /dev/zero | tr '\0' 'k' | openssl base64 -A)"
pep_b64="$(head -c 32 /dev/zero | tr '\0' 'p' | openssl base64 -A)"
printf '%s\n' "openai_api_key=test-placeholder-value" "kek_keyfile_b64=$kek_b64" \
  "db_password=dbpw-test-value" "egress_proxy_password=proxypw-test-value" \
  "pepper_b64=$pep_b64" >"$tmp/prod.enc"
expect_rc 0 "render_secrets: --sops source" env "PATH=$stub:$PATH" \
  scripts/render_secrets.sh --dir "$tmp/prod" --sops "$tmp/prod.enc"
if [[ "$(cat "$tmp/prod/db_password")" == dbpw-test-value &&
  "$(cat "$tmp/prod/egress_proxy_auth")" == backend:proxypw-test-value &&
  "$(head -c 32 /dev/zero | tr '\0' 'k')" == "$(cat "$tmp/prod/kek_keyfile")" ]]; then
  ok "render_secrets: sops values decoded into the expected files"
else
  bad "render_secrets: sops values"
fi
printf '%s\n' "openai_api_key=x" "kek_keyfile_b64=$(printf short | openssl base64 -A)" \
  "db_password=a" "egress_proxy_password=b" "pepper_b64=$pep_b64" >"$tmp/short.enc"
expect_rc nonzero "render_secrets: sops kek of wrong length rejected" env "PATH=$stub:$PATH" \
  scripts/render_secrets.sh --dir "$tmp/short" --sops "$tmp/short.enc"
printf '%s\n' "openai_api_key=x" "kek_keyfile_b64=$kek_b64" "db_password=has space" \
  "egress_proxy_password=b" "pepper_b64=$pep_b64" >"$tmp/space.enc"
expect_rc nonzero "render_secrets: password with unsafe characters rejected" env "PATH=$stub:$PATH" \
  scripts/render_secrets.sh --dir "$tmp/space" --sops "$tmp/space.enc"

# --- gen_certs.sh ------------------------------------------------------------
certs="$tmp/certs"
expect_rc 0 "gen_certs: generates CA and server certificates" env PF_DOMAIN=pf.example.test \
  scripts/gen_certs.sh --dir "$certs"
expect_rc 0 "gen_certs: caddy certificate verifies against the CA" \
  openssl verify -CAfile "$certs/ca.pem" "$certs/caddy/fullchain.pem"
expect_rc 0 "gen_certs: postgres certificate verifies against the CA" \
  openssl verify -CAfile "$certs/ca.pem" "$certs/postgres/server.crt"
san_caddy="$(openssl x509 -in "$certs/caddy/fullchain.pem" -noout -text | grep -A1 'Subject Alternative Name' | tail -n 1)"
if [[ "$san_caddy" == *"DNS:localhost"* && "$san_caddy" == *"IP Address:127.0.0.1"* && "$san_caddy" == *"DNS:pf.example.test"* ]]; then ok "gen_certs: caddy SAN localhost, 127.0.0.1, PF_DOMAIN"; else bad "gen_certs: caddy SAN ($san_caddy)"; fi
san_pg="$(openssl x509 -in "$certs/postgres/server.crt" -noout -text | grep -A1 'Subject Alternative Name' | tail -n 1 | tr -d ' ')"
if [[ "$san_pg" == "DNS:postgres" ]]; then ok "gen_certs: postgres SAN is postgres"; else bad "gen_certs: postgres SAN ($san_pg)"; fi
if [[ "$(mode_of "$certs/caddy/key.pem")" == 440 && "$(mode_of "$certs/postgres/server.key")" == 440 && "$(mode_of "$certs/ca/ca.key")" == 400 ]]; then ok "gen_certs: private keys 0440 (CA key 0400)"; else bad "gen_certs: key modes"; fi
if [[ "$(mode_of "$certs/postgres/ca.pem")" == 444 ]]; then ok "gen_certs: public CA next to the postgres server pair (0444)"; else bad "gen_certs: postgres/ca.pem missing"; fi
expect_rc nonzero "gen_certs: refuses to overwrite" scripts/gen_certs.sh --dir "$certs"
expect_rc nonzero "gen_certs: invalid PF_DOMAIN rejected" env 'PF_DOMAIN=bad name;x' scripts/gen_certs.sh --dir "$tmp/c2"

# --- preflight_net.sh --------------------------------------------------------
printf '%s\n' 10.0.0.0/8 172.17.0.0/16 192.168.1 127 >"$tmp/routes.ok"
printf '%s\n' "bridge 172.17.0.0/16 - docker0" "pf_net_egress_in 172.30.0.0/24 - br-pf-egin" >"$tmp/nets.ok"
expect_rc 0 "preflight_net: free subnets pass" scripts/preflight_net.sh --routes-file "$tmp/routes.ok" --networks-file "$tmp/nets.ok"
printf '%s\n' 172.16.0.0/12 >"$tmp/routes.wide"
expect_rc nonzero "preflight_net: covering route 172.16.0.0/12 fails" scripts/preflight_net.sh --routes-file "$tmp/routes.wide"
printf '%s\n' 172.31.0.128/25 >"$tmp/routes.narrow"
expect_rc nonzero "preflight_net: narrower route inside 172.31.0.0/24 fails" scripts/preflight_net.sh --routes-file "$tmp/routes.narrow"
printf '%s\n' 172.30 >"$tmp/routes.mac"
expect_rc nonzero "preflight_net: macOS short form 172.30 (=/16) fails" scripts/preflight_net.sh --routes-file "$tmp/routes.mac"
: >"$tmp/routes.empty"
printf '%s\n' "other_net 172.30.0.0/16 - br-1234" >"$tmp/nets.overlap"
expect_rc nonzero "preflight_net: foreign docker network overlap fails" scripts/preflight_net.sh --routes-file "$tmp/routes.empty" --networks-file "$tmp/nets.overlap"
printf '%s\n' "other_net 10.9.0.0/24 - br-pf-out" >"$tmp/nets.bridge"
expect_rc nonzero "preflight_net: foreign use of a br-pf-* bridge name fails" scripts/preflight_net.sh --routes-file "$tmp/routes.empty" --networks-file "$tmp/nets.bridge"

# --- render_nft.sh -----------------------------------------------------------
expect_rc 0 "render_nft: default interface" env -u PF_VPN_IFACE scripts/render_nft.sh --out "$tmp/nft/default.nft"
if grep -q 'iifname != "tailscale0" ct status dnat tcp dport 8443 counter drop' "$tmp/nft/default.nft"; then ok "render_nft: default VPN interface tailscale0"; else bad "render_nft: default interface rule"; fi
expect_rc 0 "render_nft: PF_VPN_IFACE=wg0" env PF_VPN_IFACE=wg0 scripts/render_nft.sh --out "$tmp/nft/wg0.nft"
if [[ "$(grep -c 'iifname != "wg0" ct status dnat' "$tmp/nft/wg0.nft")" == 1 && "$(grep -c 'iifname != "tailscale0"' "$tmp/nft/wg0.nft")" == 0 ]]; then ok "render_nft: interface substituted exactly once"; else bad "render_nft: substitution"; fi
if [[ "$(sed -n '2,3p' "$tmp/nft/wg0.nft" | tr '\n' '|')" == "table inet pf|delete table inet pf|" ]]; then ok "render_nft: rendered file replaces the table atomically"; else bad "render_nft: replace prologue"; fi
if diff <(sed '1,3d' "$tmp/nft/default.nft") infra/nft/pf.nft >/dev/null; then ok "render_nft: body identical to infra/nft/pf.nft"; else bad "render_nft: body differs from template"; fi
expect_rc nonzero "render_nft: invalid interface name rejected" env 'PF_VPN_IFACE=eth0"; drop' scripts/render_nft.sh --out "$tmp/nft/bad.nft"
expect_rc nonzero "render_nft: over-long interface name rejected" env PF_VPN_IFACE=abcdefghijklmnop scripts/render_nft.sh --out "$tmp/nft/long.nft"

# --- start.sh ----------------------------------------------------------------
printf '%s\n' '#!/usr/bin/env bash' 'exit 1' >"$stub/docker"
chmod +x "$stub/docker"
expect_rc nonzero "start: refuses without a running Docker" env "PATH=$stub:$PATH" scripts/start.sh
if grep -q "Docker is not running" "$tmp/out.txt"; then ok "start: says that Docker is not running"; else bad "start: message"; fi
expect_rc nonzero "start: unknown arguments rejected" scripts/start.sh --now

echo "infra selftest: $passed passed, $failed failed"
[[ $failed -eq 0 ]]
