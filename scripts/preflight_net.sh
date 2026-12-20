#!/usr/bin/env bash
# Subnet collision preflight (C1.5): fails if the fixed egress subnets
# 172.30.0.0/24 (net_egress_in) or 172.31.0.0/24 (net_egress_out) overlap a host
# route or a Docker network that does not belong to this compose project ("pf"),
# or if a foreign Docker network already uses one of the br-pf-* bridge names.
# Usage: scripts/preflight_net.sh [--routes-file <file>] [--networks-file <file>]
#   test inputs: routes file = one IPv4 CIDR per line; networks file = lines
#   "<name> <cidr|-> <bridge-name|->". Without them the host and Docker are queried.
set -euo pipefail

routes_file=""
networks_file=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --routes-file)
      routes_file="$2"
      shift 2
      ;;
    --networks-file)
      networks_file="$2"
      shift 2
      ;;
    *)
      echo "usage: $0 [--routes-file <file>] [--networks-file <file>]" >&2
      exit 2
      ;;
  esac
done

fixed=(172.30.0.0/24 172.31.0.0/24)
bridges=(br-pf-pub br-pf-web br-pf-data br-pf-llm br-pf-egin br-pf-out)

# Normalise "a.b[.c[.d]][/len]" (Linux "ip route" and macOS "netstat -rn" forms).
normalise() {
  local in="$1" addr len
  addr="${in%%/*}"
  if [[ "$in" == */* ]]; then len="${in#*/}"; else len=""; fi
  local -a parts=()
  IFS=. read -r -a parts <<<"$addr"
  local n=${#parts[@]}
  if [[ $n -lt 1 || $n -gt 4 ]]; then
    return 1
  fi
  local p
  for p in "${parts[@]}"; do
    [[ "$p" =~ ^[0-9]+$ ]] && ((p <= 255)) || return 1
  done
  while [[ ${#parts[@]} -lt 4 ]]; do parts+=(0); done
  [[ -n "$len" ]] || len=$((n * 8))
  [[ "$len" =~ ^[0-9]+$ ]] && ((len <= 32)) || return 1
  printf '%s.%s.%s.%s/%s\n' "${parts[0]}" "${parts[1]}" "${parts[2]}" "${parts[3]}" "$len"
}

to_int() {
  local -a o=()
  IFS=. read -r -a o <<<"$1"
  printf '%s\n' $(((o[0] << 24) | (o[1] << 16) | (o[2] << 8) | o[3]))
}

overlaps() {
  local a="$1" b="$2" al bl l mask
  al="${a#*/}"
  bl="${b#*/}"
  l=$((al < bl ? al : bl))
  if ((l == 0)); then mask=0; else mask=$(((0xFFFFFFFF << (32 - l)) & 0xFFFFFFFF)); fi
  (($(($(to_int "${a%/*}") & mask)) == $(($(to_int "${b%/*}") & mask))))
}

host_routes() {
  if [[ -n "$routes_file" ]]; then
    cat "$routes_file"
  elif [[ "$(uname -s)" == Linux ]]; then
    # Routes of this project's own bridges (stack already up) are not collisions.
    ip -4 route show 2>/dev/null | awk '$1 != "default" && $0 !~ / dev br-pf-/ { print $1 }'
  else
    netstat -rn -f inet 2>/dev/null | awk 'NR > 4 && $1 != "default" && $1 ~ /^[0-9]/ { print $1 }'
  fi
}

docker_networks() {
  if [[ -n "$networks_file" ]]; then
    cat "$networks_file"
    return 0
  fi
  if [[ -n "$routes_file" ]]; then
    return 0
  fi
  local id
  for id in $(docker network ls -q); do
    docker network inspect "$id" --format \
      '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}- {{index .Options "com.docker.network.bridge.name"}}'
  done
}

fail=0
while IFS= read -r route; do
  [[ -n "$route" ]] || continue
  if ! cidr="$(normalise "$route")"; then
    continue
  fi
  for f in "${fixed[@]}"; do
    if overlaps "$cidr" "$f"; then
      echo "FAIL: host route $route overlaps $f" >&2
      fail=1
    fi
  done
done < <(host_routes)

while IFS= read -r line; do
  [[ -n "$line" ]] || continue
  read -r -a fields <<<"$line"
  name="${fields[0]}"
  if [[ "$name" == pf_* ]]; then
    continue
  fi
  for field in "${fields[@]:1}"; do
    if [[ "$field" == */* ]] && cidr="$(normalise "$field")"; then
      for f in "${fixed[@]}"; do
        if overlaps "$cidr" "$f"; then
          echo "FAIL: docker network $name ($field) overlaps $f" >&2
          fail=1
        fi
      done
    fi
    for b in "${bridges[@]}"; do
      if [[ "$field" == "$b" ]]; then
        echo "FAIL: docker network $name already uses bridge name $b" >&2
        fail=1
      fi
    done
  done
done < <(docker_networks)

if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
echo "PASS: preflight_net (172.30.0.0/24, 172.31.0.0/24 and br-pf-* are free)"
