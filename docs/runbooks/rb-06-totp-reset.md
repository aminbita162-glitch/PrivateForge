# RB-06: Offline TOTP reset

Use this when an account cannot pass the second factor any more: the authenticator is lost
and no recovery code is left. With a recovery code, use `POST /api/v1/auth/recovery/use`
(the login page) instead; no host access is needed for that.

The command needs access to the host and the KEK (`PF_KEK_KEYFILE`, or the passphrase in
attended mode). It does not reveal or change the password.

`pfctl` below stands for:

```
docker compose --profile core exec backend python -m app.cli.main
```

## 1. Before

1. Confirm the identity of the person asking, in person or over a known channel. A reset
   lowers the account to password-only until the next login.
2. If a compromise is possible, treat it as RB-02 first.
3. Look at what would happen:
   `pfctl admin totp-reset --email <address> --dry-run`

## 2. Reset

1. `pfctl admin totp-reset --email <address>`
2. In attended mode, enter the KEK passphrase when asked.

In one transaction this disables TOTP, deletes the TOTP secret and all recovery codes,
voids pending logins, revokes every session of the account, and writes the audit events
`admin.totp_reset` and `session.revoked`.

## 3. Enroll again (immediately)

1. Log in with the password. The session is limited to the account setup.
2. Scan the new code and enter two consecutive codes.
3. Store the 10 new recovery codes offline. They are shown once.

## 4. Verify

1. `pfctl audit verify` reports OK.
2. The account shows TOTP as enabled, and a new login asks for a code.

## 5. If something fails

| Output | Meaning | Action |
| --- | --- | --- |
| `FAILED: WrongKekError` | The key file or passphrase does not open the key registry | Check the KEK source (RB-05). Nothing was changed. |
| `FAILED: NotInitializedError` | `pfctl init-keys` never ran | Initialize the keys first. Nothing was changed. |
| `FAILED: no such account` | The address is not an account | Check the address. |
| Login answers 429 | The account is locked after failed attempts | `pfctl admin unlock-account --email <address>`. A lock on a client address ends by itself after at most 1 h. |
