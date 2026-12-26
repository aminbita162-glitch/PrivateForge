# RB-03: Deploy and rollback

A release is a commit or tag of this repository. Images are built on the host from pinned bases;
nothing is pulled at run time. On Linux run the scripts as root where `run/` belongs to root.

In production a release starts only through `scripts/deploy.sh` (ADR-025). It never builds, and it
says `REFUSED` unless commit, images, SBOMs and the report of all gates carry the signature of the
owner. `scripts/up.sh` starts whatever is built; it is for development.

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. Before

1. CI of the commit is green.
2. `scripts/backup/backup.sh` ends with `backup: done`. This snapshot is the way back.
3. Write down the running commit: `git rev-parse HEAD`.
4. Does the release change the schema?
   `git diff --stat HEAD <new> -- backend/alembic/versions`. Any line means yes.

## 2. The signing key, once

On your own machine, never on the production host, with a stick or another place outside of the
repository: `scripts/attest.sh keygen <directory>`. It asks for a password of 12 characters or more.

- `cosign.key` stays in that directory. Make a copy and keep it with the escrow (RB-10).
- `infra/signing/cosign.pub` is the public key. Commit and push it. Whoever can change this file can
  replace the owner, so look at every later change of it.

A lost or seen key: make a new pair in a new directory and commit the new public key. Releases with
old signatures are refused from then on.

## 3. Deploy

On the host, in the checkout:

1. `git fetch --tags && git switch --detach <new>`
2. `scripts/frontend.sh install && scripts/frontend.sh build`
3. `scripts/nightly_images.sh core`, which only builds. The old containers go on.
4. `scripts/attest.sh prepare core` writes `release/`: commit, digests and one SBOM for each image.
5. The report of all gates, one of these:
   - from the green CI run of the same commit (compare `headSha` with `git rev-parse HEAD`):
     `gh run view <id> --json headSha,jobs > run.json`, then
     `PF_CI_NEEDS="$(jq '[.jobs[] | {(.name): {result: .conclusion}}] | add' run.json)" scripts/check_all.sh --collect`
   - or everything again on a machine without a running `pf` stack: `scripts/check_all.sh` (more than an
     hour)
6. `scripts/attest.sh report` lists Critical and High findings. Section 6 says what to do with them.

On your own machine, in a checkout of the same commit, with the directory `release/` of the host:

7. Read `release/images.json` and `release/check_all.json`. Your signature says that you did.
8. `scripts/attest.sh sign <directory of the key>`, then bring `release/` back to the host.

On the host again:

9. `scripts/deploy.sh --verify-only` says `VERIFIED` and lists the gates that wait for you.
10. Only with a schema change: `docker compose --profile core stop backend worker`, then
    `pfctl migrate`.
11. `scripts/deploy.sh`

## 4. Verify

1. `pfctl db-check` and `pfctl audit verify` report OK.
2. `scripts/check_hardening.sh` and `tests/net/egress_test.sh`: every line is PASS.
3. Log in, open an old conversation, send one message to a local model.
4. The page "System" shows no new alert after the next run of `scripts/alerts.sh`.

## 5. Roll back

Keep the directory `release/` of the running version under another name until the new one has proved
itself.

- **Without a schema change**: `git switch --detach <old>`, then section 3 again. The build has the
  same inputs but not always the same digest, so it needs a new signature. In an emergency
  `scripts/up.sh` starts it without one; write down why.
- **With a schema change**: the old version does not know the new schema, and there is no
  downgrade. Go back to the snapshot of section 1: `git switch --detach <old>`, then RB-04
  section 3 with `--snapshot ID`. Everything written after that snapshot is lost, so make a
  `pfctl export` first when the new version still runs (RB-09).

## 6. Findings in the images

`deploy.sh` stops at every Critical or High finding, also when nobody has a fix for it.

1. With a fix: update the pin or the package, and build again. CI refuses these on its own.
2. Without a fix: read the advisory. Is the vulnerable part used here, and can anybody reach it?
3. If you accept it, add a row to `docs/WAIVERS.md` with the scanner `grype`, a reason and a date not
   further away than three months. Commit it, then section 3 from step 4: the checksum of this file is
   part of what you sign. An expired row makes the
   check fail.

## 7. If something fails

| What | Meaning | Action |
| --- | --- | --- |
| `REFUSED: ...` | The rest of the line says what is not proven | Nothing was started. Never edit files in `release/`; repeat the step that makes them |
| A build fails three times | A pinned download is not reachable or has another content | Nothing changed; the old containers still run. Try later |
| `pfctl migrate` fails | Every migration is one transaction | The old schema is still there: roll back without a schema change |
| The backend is not healthy | `docker compose logs backend` names the setting | Fix it, or roll back |
