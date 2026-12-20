#!/usr/bin/env bash
# Renders infra/nft/pf.nft (C1.3) with the VPN interface name and writes a loadable
# ruleset that atomically replaces any previous "inet pf" table.
# Usage: scripts/render_nft.sh [--out <file>]   (PF_VPN_IFACE, default tailscale0)
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
out="$root/run/nft/pf.nft"
if [[ "${1:-}" == --out ]]; then
  out="$2"
elif [[ $# -gt 0 ]]; then
  echo "usage: $0 [--out <file>]" >&2
  exit 2
fi
iface="${PF_VPN_IFACE:-tailscale0}"
if [[ ! "$iface" =~ ^[A-Za-z0-9_.-]{1,15}$ ]]; then
  echo "render_nft: PF_VPN_IFACE must match [A-Za-z0-9_.-]{1,15}" >&2
  exit 2
fi
template="$root/infra/nft/pf.nft"
if [[ "$(grep -c 'iifname != "tailscale0"' "$template")" != 1 ]]; then
  echo "render_nft: template must contain exactly one VPN interface rule" >&2
  exit 1
fi
mkdir -p "$(dirname "$out")"
{
  echo "# rendered by scripts/render_nft.sh (PF_VPN_IFACE=$iface); do not edit"
  echo "table inet pf"
  echo "delete table inet pf"
  sed "s/iifname != \"tailscale0\"/iifname != \"$iface\"/" "$template"
} >"$out"
echo "render_nft: wrote $out (vpn iface $iface)"
