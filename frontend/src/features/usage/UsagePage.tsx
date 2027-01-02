/** Usage and cost (Phase 15 D4): budget, circuit, quota and a chart by profile. */

import { useState, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { isAdmin, useAuth } from "../../app/stores.js";
import { ReauthForm } from "../../components/ReauthForm.js";
import * as api from "../../lib/api/endpoints.js";
import type { UsageReply, WindowItem } from "../../lib/api/schema.js";
import { errorText } from "../../lib/errors.js";
import { bars, type Measure } from "./series.js";
import { colorOf, UsageChart } from "./UsageChart.js";

const PERIODS: readonly api.Period[] = ["day", "week", "month"];
const MEASURES: readonly Measure[] = ["cost", "tokens", "requests"];

export function usd(value: number | string): string {
  return `$${Number(value).toFixed(4)}`;
}

/** Share of a cap that is spent or reserved, 0 to 100. A cap of zero is always used up. */
export function share({ cap_usd, spent_usd, reserved_usd }: WindowItem): number {
  const cap = Number(cap_usd);
  return cap === 0 ? 100 : Math.min(100, (100 * (Number(spent_usd) + Number(reserved_usd))) / cap);
}

export function BudgetView({ usage }: { usage: UsageReply }): JSX.Element {
  const { t } = useTranslation();
  const open = usage.circuit_open;
  return (
    <section>
      <h3>{t("usage.budget")}</h3>
      <p data-testid="circuit" className={open.length > 0 ? "error" : ""}>
        {open.length > 0
          ? t("usage.circuitOpen", { reasons: open.join(", ") })
          : t("usage.circuitClosed")}
      </p>
      <ul className="library">
        {usage.budget.map((row) => (
          <li key={row.window} className="library-row" data-testid="budget-window">
            <div>
              <strong>{t(`usage.window.${row.window}`, { defaultValue: row.window })}</strong>
              <progress
                max={100}
                value={share(row)}
                aria-label={t(`usage.window.${row.window}`, { defaultValue: row.window })}
              />
              <span dir="ltr">
                {usd(Number(row.spent_usd) + Number(row.reserved_usd))} / {usd(row.cap_usd)}
              </span>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Controls({ usage }: { usage: UsageReply }): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [amount, setAmount] = useState(usage.quota_usd === null ? "" : usd(usage.quota_usd).slice(1));
  const [pending, setPending] = useState<(() => Promise<unknown>) | null>(null);

  const ask = (work: () => Promise<unknown>): void => {
    setPending(() => work);
  };
  const confirmed = async (): Promise<void> => {
    await pending?.();
    setPending(null);
    await queryClient.invalidateQueries({ queryKey: ["usage"] });
  };

  return (
    <section>
      <h3>{t("usage.quota")}</h3>
      <p className="hint">{t("usage.quotaHint", { limit: usd(usage.limit_usd) })}</p>
      <p data-testid="quota">
        {usage.quota_usd === null
          ? t("usage.quotaNone")
          : t("usage.quotaNow", { amount: usd(usage.quota_usd) })}
      </p>
      <form
        className="row"
        onSubmit={(event) => {
          event.preventDefault();
          ask(() => api.setQuota(amount));
        }}
      >
        <input
          type="number"
          name="quota"
          min="0"
          max={usage.limit_usd}
          step="0.01"
          dir="ltr"
          required
          aria-label={t("usage.quotaAmount")}
          value={amount}
          onChange={(event) => {
            setAmount(event.target.value);
          }}
        />
        <button type="submit" className="primary">
          {t("usage.quotaSet")}
        </button>
        {usage.quota_usd !== null && (
          <button
            type="button"
            onClick={() => {
              ask(() => api.setQuota(null));
            }}
          >
            {t("usage.quotaRemove")}
          </button>
        )}
      </form>
      {usage.circuit_open.length > 0 && (
        <div>
          <button
            type="button"
            onClick={() => {
              ask(api.resetBudget);
            }}
          >
            {t("usage.reset")}
          </button>
        </div>
      )}
      {pending !== null && (
        <ReauthForm
          scope="budget_override"
          action={confirmed}
          onCancel={() => {
            setPending(null);
          }}
        />
      )}
    </section>
  );
}

function Report({ usage }: { usage: UsageReply }): JSX.Element {
  const { t } = useTranslation();
  const models = useQuery({ queryKey: ["models"], queryFn: api.models });
  const [measure, setMeasure] = useState<Measure>("cost");
  const profiles = [...new Set(usage.series.map((item) => item.model_profile_id))].sort();
  const nameOf = (id: string): string =>
    models.data?.models.find((model) => model.id === id)?.display_name ?? id;
  const format = (value: number): string => (measure === "cost" ? usd(value) : String(value));
  return (
    <>
      <div className="tabs" role="group" aria-label={t("usage.measure")}>
        {MEASURES.map((name) => (
          <button
            key={name}
            type="button"
            aria-pressed={name === measure}
            onClick={() => {
              setMeasure(name);
            }}
          >
            {t(`usage.${name}`)}
          </button>
        ))}
      </div>
      <UsageChart
        bars={bars(usage, measure)}
        profiles={profiles}
        label={t("usage.chart", { measure: t(`usage.${measure}`), period: t(`usage.${usage.period}`) })}
        format={format}
      />
      {usage.series.length === 0 ? (
        <p className="hint">{t("usage.empty")}</p>
      ) : (
        <div className="table-scroll" role="region" aria-label={t("usage.table")} tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th scope="col">{t("usage.from")}</th>
                <th scope="col">{t("usage.profile")}</th>
                <th scope="col">{t("usage.requests")}</th>
                <th scope="col">{t("usage.tokens")}</th>
                <th scope="col">{t("usage.cost")}</th>
              </tr>
            </thead>
            <tbody>
              {[...usage.series].reverse().map((item) => (
                <tr key={`${item.start}-${item.model_profile_id}`} data-testid="usage-row">
                  <td dir="ltr">{item.start.slice(0, 10)}</td>
                  <td>
                    <svg className="swatch" viewBox="0 0 10 10" aria-hidden="true">
                      <rect
                        className={colorOf(profiles, item.model_profile_id)}
                        width={10}
                        height={10}
                      />
                    </svg>{" "}
                    <bdi>{nameOf(item.model_profile_id)}</bdi>
                  </td>
                  <td dir="ltr">{item.requests}</td>
                  <td dir="ltr">
                    {item.tokens_in} + {item.tokens_out}
                  </td>
                  <td dir="ltr">{usd(item.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export function UsagePage(): JSX.Element {
  const { t } = useTranslation();
  const me = useAuth((state) => state.me);
  const [period, setPeriod] = useState<api.Period>("day");
  const usage = useQuery({
    queryKey: ["usage", period],
    queryFn: () => api.usage(period),
    placeholderData: (previous) => previous,
  });
  const data = useQuery({ queryKey: ["data-usage"], queryFn: api.dataUsage });
  return (
    <main className="library-page">
      <h1>{t("usage.title")}</h1>
      <h2>{t("usage.credits")}</h2>
      {usage.isPending && <p>{t("common.loading")}</p>}
      {usage.isError && (
        <p className="error" role="alert">
          {errorText(t, usage.error)}
        </p>
      )}
      {usage.data !== undefined && (
        <>
          <BudgetView usage={usage.data} />
          {me !== null && isAdmin(me) && <Controls usage={usage.data} />}
          <section>
            <h3>{t("usage.report")}</h3>
            <div className="tabs" role="group" aria-label={t("usage.period")}>
              {PERIODS.map((name) => (
                <button
                  key={name}
                  type="button"
                  aria-pressed={name === period}
                  onClick={() => {
                    setPeriod(name);
                  }}
                >
                  {t(`usage.${name}`)}
                </button>
              ))}
            </div>
            <Report usage={usage.data} />
          </section>
        </>
      )}
      <section>
        <h2>{t("usage.data")}</h2>
        {data.isPending && <p>{t("common.loading")}</p>}
        {data.isError && <p role="alert" className="error">{errorText(t, data.error)}</p>}
        {data.data !== undefined && (
          <p>{t("usage.storedBytes", { bytes: data.data.stored_bytes.toLocaleString() })}</p>
        )}
      </section>
    </main>
  );
}
