# RB-11: Budget breaker trip

Use this when requests to OpenAI profiles are refused with `BUDGET_EXCEEDED` (402) or
`BUDGET_CIRCUIT_OPEN` (503). Local models are never affected.

`pfctl` below stands for:

```
docker compose --profile core exec backend python -m app.cli.main
```

## 1. How it works

`PF_MONTHLY_BUDGET_USD` (in `.env`; 0 refuses everything with a price) sets three caps: 10 %
per hour, 20 % per day, 100 % per month (UTC). Every request reserves its worst case before it
is sent: input tokens x input price + maximum output x output price.

| Answer | Reason | Ends |
| --- | --- | --- |
| 402 `BUDGET_EXCEEDED` | The request does not fit into a cap (`details.window`) | With the next hour, day or month, or with a higher budget |
| 503 `BUDGET_CIRCUIT_OPEN`, `burn_rate` | More than 40 % of the daily cap was spent within 15 minutes | Only with a reset |
| 503 `BUDGET_CIRCUIT_OPEN`, `loop` | The same payload was sent three times within 60 s | Only with a reset |

An open circuit survives a restart.

## 2. Look first

1. `pfctl budget status` shows caps, spending, reservations and the open reasons.
2. Find the cause: `GET /api/v1/usage` lists the month by model profile. For `loop`, look for a
   client or script that repeats a request. For unexpected spending, treat it as RB-02.

## 3. Act

- One request must go through although a cap is reached: re-authenticate with the scope
  `budget_override`, then send that request with the header `X-Budget-Override: true`. This
  does not work while the circuit is open.
- Close the circuit: `pfctl budget reset` (needs the KEK), or `POST /api/v1/usage/budget/reset`
  after a re-authentication with the scope `budget_override`. Spending from before the reset no
  longer counts for the burn rate; the caps still count it.
- Raise the budget: change `PF_MONTHLY_BUDGET_USD` in `.env` and run `scripts/up.sh`.

## 4. Verify

1. `pfctl budget status` ends with `circuit: closed`.
2. `pfctl audit verify` reports OK; the audit log holds `budget.tripped` and `budget.reset`.

## 5. Prices

Costs are only as right as the prices of the profile. They are USD per token (price per million
divided by 1,000,000) and are set with
`pfctl models set --profile <name> --price-in <usd> --price-out <usd>`.
