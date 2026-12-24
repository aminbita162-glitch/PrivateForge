# Vulnerability waivers

Scanner findings (pip-audit, npm audit, Trivy) are never waived silently. A waiver
is valid only if it is listed here, has an expiry date, and was added in a commit
approved by the owner (Amin Azimi). Expired waivers fail review and must be
removed or renewed by the owner. `scripts/backend.sh audit` reads this table: it
ignores only the pip-audit rows, and it fails when any row is incomplete or its
expiry date has passed (the date itself is the last valid day).

| ID | Advisory | Package@version | Scanner | Reason | Expires (UTC date) | Approved by |
| --- | --- | --- | --- | --- | --- | --- |
| W-001 | GHSA-rr9w-vmjp-9cg9 | pillow@13.0.0 | pip-audit | CVE-2026-137940, a crash in `ImageMath`; no fixed release exists. `ImageMath` is not used, only PNG, JPEG and WEBP are decoded, and parsing runs in the sandbox process (KG-043). | 2027-01-31 | Amin Azimi, 2026-12-24 |
