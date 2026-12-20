#!/usr/bin/env bash
# [L] gate (Phase 3 D6): run by the owner ON THE LINUX HOST after a reboot.
# Verifies that the PrivateForge nftables table is loaded after Docker and persists:
#   1. "table inet pf" is loaded with chains out_rules, forward_guard, input_guard;
#   2. /etc/nftables.conf includes the rendered ruleset (run/nft/pf.nft copy);
#   3. nftables.service is enabled and ordered after docker.service;
#   4. the br-pf-* bridges exist (stack up) so the iifname rules can match (V2).
# Result goes to docs/verify.md (PENDING until run). Needs root for "nft list".
set -euo pipefail
if [[ "$(uname -s)" != Linux ]]; then
  echo "SKIP-DEV(needs Linux host): check_nft_persist.sh is an [L] gate"
  exit 2
fi
pass=0
fail=0
check() {
  if [[ "$1" == yes ]]; then
    echo "PASS $2"
    pass=$((pass + 1))
  else
    echo "FAIL $2"
    fail=$((fail + 1))
  fi
}
ruleset="$(nft list table inet pf 2>/dev/null || true)"
for chain in out_rules forward_guard input_guard; do
  check "$(grep -q "chain $chain " <<<"$ruleset" && echo yes || echo no)" "table inet pf has chain $chain"
done
check "$(grep -Eqs '^[[:space:]]*include[[:space:]]+".*pf\.nft"' /etc/nftables.conf && echo yes || echo no)" \
  "/etc/nftables.conf includes the PrivateForge ruleset"
check "$( [[ "$(systemctl is-enabled nftables.service 2>/dev/null || true)" == enabled ]] && echo yes || echo no)" \
  "nftables.service is enabled"
after="$(systemctl show -p After nftables.service 2>/dev/null || true)"
check "$(grep -q 'docker.service' <<<"$after" && echo yes || echo no)" "nftables.service is ordered after docker.service"
for b in br-pf-pub br-pf-web br-pf-data br-pf-llm br-pf-egin br-pf-out; do
  check "$(ip link show "$b" >/dev/null 2>&1 && echo yes || echo no)" "bridge $b exists (V2)"
done
echo "check_nft_persist: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
