import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { JSX } from "react";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it } from "vitest";

import { isAdmin } from "../src/app/stores";
import i18n from "../src/i18n/index";
import { lines, PolicyForm } from "../src/features/settings/PolicySettings";
import { BannerView } from "../src/features/system/AlertBanner";
import { EscrowView } from "../src/features/system/EscrowWarning";
import { OperationsView, paramsOf } from "../src/features/system/Operations";
import { bars, type Measure } from "../src/features/usage/series";
import { UsageChart } from "../src/features/usage/UsageChart";
import { BudgetView, share } from "../src/features/usage/UsagePage";
import type { AlertsReply, MeReply, OperationItem, PeriodItem, UsageReply } from "../src/lib/api/schema";

function render(element: JSX.Element): string {
  return renderToStaticMarkup(<I18nextProvider i18n={i18n}>{element}</I18nextProvider>);
}

const QUIET: AlertsReply = {
  checked_at: "2026-03-01T00:00:00Z",
  stale: false,
  worst: null,
  items: [],
};

function item(start: string, profile: string, cost: string): PeriodItem {
  return {
    start,
    model_profile_id: profile,
    cost_usd: cost,
    requests: 2,
    tokens_in: 10,
    tokens_out: 5,
  };
}

const USAGE: UsageReply = {
  budget: [
    { window: "daily", start: "x", cap_usd: "2", spent_usd: "1", reserved_usd: "0.5" },
    { window: "hourly", start: "x", cap_usd: "0", spent_usd: "0", reserved_usd: "0" },
  ],
  circuit_open: [],
  limit_usd: "10",
  quota_usd: null,
  month: [],
  period: "month",
  since: "2025-04-01T00:00:00Z",
  series: [
    item("2025-04-01T00:00:00Z", "a", "1"),
    item("2026-03-01T00:00:00Z", "a", "1.5"),
    item("2026-03-01T00:00:00Z", "b", "0.5"),
  ],
};

describe("alert banner", () => {
  it("is absent only while a recent check found nothing", () => {
    expect(render(<BannerView alerts={QUIET} />)).toBe("");
    expect(render(<BannerView alerts={{ ...QUIET, stale: true }} />)).toContain(
      "yellow",
    );
  });

  it("takes the colour of the worst alert", () => {
    const alert = { code: "DISK_FULL", severity: "critical", detail: "90% used", since: null } as const;
    const html = render(
      <BannerView alerts={{ ...QUIET, worst: "critical", items: [alert] }} />,
    );
    expect(html).toContain("alert-banner red");
    expect(html).not.toContain("system.alert.");
  });
});

describe("usage", () => {
  it("has a bar for every period, also for empty ones", () => {
    const all = bars(USAGE, "cost");
    expect(all).toHaveLength(12);
    expect(all.map(({ total }) => total)).toEqual([1, ...Array<number>(10).fill(0), 2]);
    expect(all[11]).toMatchObject({ start: "2026-03-01", parts: [{ value: 1.5 }, { value: 0.5 }] });
    const totals = (measure: Measure): number | undefined => bars(USAGE, measure)[11]?.total;
    expect([totals("tokens"), totals("requests")]).toEqual([30, 4]);
  });

  it.each([
    ["day", "2026-01-31T00:00:00Z", 30, "2026-03-01"],
    ["week", "2025-12-08T00:00:00Z", 12, "2026-02-23"],
  ] as const)("counts by %s like the server", (period, since, count, last) => {
    const all = bars({ period, since, series: [] }, "cost");
    expect(all).toHaveLength(count);
    expect(all.at(-1)?.start).toBe(last);
  });

  it("draws the chart without inline styles, also without any usage", () => {
    for (const series of [USAGE.series, []]) {
      const html = render(
        <UsageChart
          bars={bars({ ...USAGE, series }, "cost")}
          profiles={["a", "b"]}
          label="Cost"
          format={String}
        />,
      );
      expect(html).not.toMatch(/\sstyle=|NaN|Infinity/);
      expect(html.match(/<rect/g) ?? []).toHaveLength(series.length);
    }
  });

  it("shows the budget and an open circuit", () => {
    expect(USAGE.budget.map(share)).toEqual([75, 100]);
    expect(render(<BudgetView usage={USAGE} />)).toContain("$1.5000 / $2.0000");
    const open = render(<BudgetView usage={{ ...USAGE, circuit_open: ["loop"] }} />);
    expect(open).toMatch(/class="error"[^>]*>[^<]*loop/);
  });
});

describe("privacy settings", () => {
  it("shows what is stored and asks before a change", () => {
    const html = render(
      <QueryClientProvider client={new QueryClient()}>
        <PolicyForm
          saved={{
            default_sensitivity: "LOCAL_ONLY",
            watchlist: [{ text: "Falcon", is_regex: true }],
            glossary: ["one", "two"],
            escrow_confirmed: true,
          }}
        />
      </QueryClientProvider>,
    );
    expect(html).toContain('value="Falcon"');
    expect(html).toContain("one\ntwo");
    expect(html).toMatch(/<option value="LOCAL_ONLY" selected/);
    expect(html).toMatch(/name="escrow_confirmed" checked/);
    expect(html).not.toContain("reauth_password");
  });

  it("reads one term per line", () => {
    expect(lines(" one \n\n two\n")).toEqual(["one", "two"]);
  });
});

describe("protected operations", () => {
  const operation = (state: OperationItem["state"], break_glass = false): OperationItem => ({
    id: state,
    kind: "global_purge",
    state,
    requested_at: "2026-03-01T00:00:00Z",
    executes_at: "2026-03-02T00:00:00Z",
    expires_at: "2026-03-09T00:00:00Z",
    line: "privateforge-operation-v1 synthetic",
    break_glass,
  });
  const view = (items: OperationItem[], offline_key: string | null): string =>
    render(
      <OperationsView
        reply={{ offline_key, items, kinds: [{ kind: "global_purge", phrase: "PURGE" }] }}
        done={() => Promise.resolve()}
        cancel={() => undefined}
      />,
    );

  it("offers only what the state allows", () => {
    const waiting = view([operation("PENDING")], "AB");
    expect(waiting).toContain("privateforge-operation-v1 synthetic");
    expect(waiting).toContain(i18n.t("operations.cancel"));
    const allowed = view([operation("AUTHORIZED", true)], "AB");
    expect(allowed).toContain(i18n.t("operations.cancel"));
    expect(allowed).toContain(i18n.t("operations.breakGlass"));
    expect(allowed).not.toContain("privateforge-operation-v1");
    expect(view([operation("EXECUTED")], "AB")).not.toContain(i18n.t("operations.cancel"));
  });

  it("says that a key is missing", () => {
    expect(view([], null)).toContain("set-key");
    expect(view([], "AB")).toContain(i18n.t("operations.key", { id: "AB" }));
  });

  it("sends the parameters of the kind and nothing else", () => {
    expect(paramsOf("global_purge", { recipient: "x" })).toEqual({});
    expect(paramsOf("full_export", { recipient: " age1x " })).toEqual({ recipient: "age1x" });
    expect(paramsOf("backup_policy", { keep_daily: "3" })).toEqual({
      keep_daily: 3,
      keep_weekly: 8,
      keep_monthly: 12,
      offsite: "",
    });
  });

  it("warns until the escrow is confirmed", () => {
    expect(render(<EscrowView confirmed={false} />)).toContain("escrow-warning");
    expect(render(<EscrowView confirmed />)).toBe("");
  });
});

it("offers the administration to the owner and administrators only", () => {
  const me = (role: string): MeReply => ({ role }) as MeReply;
  expect(["owner", "admin", "user", ""].map((role) => isAdmin(me(role)))).toEqual([
    true,
    true,
    false,
    false,
  ]);
});
