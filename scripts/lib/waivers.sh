#!/usr/bin/env bash
# Reads the owner-approved vulnerability waivers from docs/WAIVERS.md.
# Usage (sourced): pf_waivers <scanner>  -> prints one advisory id per line.
# Fails on an incomplete row and on a row whose expiry date (UTC, inclusive) has
# passed, so an expired waiver turns the audit red even if the finding is gone.
# shellcheck shell=bash

pf_waivers() {
  local scanner="$1" file today
  file="$(git rev-parse --show-toplevel)/docs/WAIVERS.md"
  if [[ ! -f "$file" ]]; then
    echo "WAIVERS.md not found: $file" >&2
    return 1
  fi
  today="$(date -u +%Y-%m-%d)"
  awk -F'|' -v scanner="$scanner" -v today="$today" '
    function trim(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
    function bad(why) { print "WAIVERS.md line " NR ": " why > "/dev/stderr"; failed = 1 }
    !/^\|/ || /^\| *(ID|---) *\|/ { next }
    {
      if (NF != 9) { bad("expected 7 columns"); next }
      advisory = trim($3); tool = trim($5); expires = trim($7)
      # GO- is the Go vulnerability database; grype reports it for the Go parts of binaries (age).
      if (advisory !~ /^(GHSA|CVE|PYSEC|GO)-[A-Za-z0-9-]+$/) { bad("invalid advisory id"); next }
      if (trim($4) == "" || trim($6) == "" || trim($8) == "") { bad("empty column"); next }
      if (expires !~ /^20[0-9][0-9]-[01][0-9]-[0-3][0-9]$/) { bad("invalid expiry date"); next }
      if ((expires "") < (today "")) { bad(advisory " expired on " expires); next }
      if (tool == scanner) ids[++n] = advisory
    }
    END {
      if (failed) exit 1
      for (i = 1; i <= n; i++) print ids[i]
    }' "$file"
}
