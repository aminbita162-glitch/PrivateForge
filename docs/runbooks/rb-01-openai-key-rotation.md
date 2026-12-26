# RB-01: OpenAI key rotation

Use this to set the first key, every 6 months, after the alert `PROVIDER_AUTH`, and at once when
somebody may have seen the key. Local models are not affected.

The key exists in one place on this host: `run/secrets/openai_api_key` (group 10100, mode 0440). The
backend reads it at its start. It is never in the database, a backup, a log or an image.

`pfctl` below stands for

```
docker compose --profile maintenance run --rm pfctl
```

## 1. Before

1. In the account of the provider, make a new key that may only use the models of your profiles, and
   set a monthly limit there as well. It is the second barrier behind `PF_MONTHLY_BUDGET_USD`.
2. Was the old key seen by somebody? Then revoke it there now and accept that external profiles
   fail until section 2 is done. Continue with RB-02.
3. Check the settings of the account for the retention of data. The application sends `store=false`
   with every call; everything else is decided there.

## 2. Replace the key

On Linux as root. The key must not appear in the history of the shell, so it is read, not typed as
an argument:

```
umask 077
read -rs key && printf '%s' "$key" > run/secrets/openai_api_key.next && unset key
chgrp 10100 run/secrets/openai_api_key.next && chmod 0440 run/secrets/openai_api_key.next
mv run/secrets/openai_api_key.next run/secrets/openai_api_key
docker compose --profile core up --detach --wait --force-recreate --no-deps backend
```

On Docker Desktop leave out `chgrp`. If the secrets come from a sops file, change `openai_api_key`
there too, or the next installation gets the old key.

First key only: in `.env` set `PF_PROVIDER_MODE=openai`, `PF_EXTERNAL_PROVIDER_ENABLED=true` and
`PF_MONTHLY_BUDGET_USD`, and on the production host `PF_ENV=production`. Then `scripts/up.sh`, and set
model, context window and prices of every profile with `pfctl models set` and `pfctl models enable`.

## 3. Verify

1. The page "System" shows every check as `ok` and the external providers as available.
2. `scripts/contract_openai.sh --responses-model <id> --chat-model <id>` ends with
   `contract_openai: PASS (3 calls)`. It costs less than a cent and never prints the key.
3. Send one message with an external profile.
4. Revoke the old key in the account of the provider. Repeat step 3.
5. The alert `PROVIDER_AUTH` ends within an hour.

## 4. If something fails

| What | Meaning | Action |
| --- | --- | --- |
| `PROVIDER_AUTH` in an answer | The provider rejects the key | Section 2 again: a line feed or a missing character |
| `EXTERNAL_PROVIDER_DISABLED` | The two settings of `.env` are missing | Section 2, first key |
| `EXTERNAL_PROVIDER_LOCKED` | A check of the start failed | The page "System" names it; RB-07 section 6 |
| `BUDGET_EXCEEDED` | The budget is 0 or used up | RB-11 |

There is no way back to a revoked key. While no key works, use local models.
