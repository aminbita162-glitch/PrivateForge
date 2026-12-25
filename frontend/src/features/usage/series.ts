/** Turns the usage report into bars: one per day, week or month, also where nothing was used. */

import type { PeriodItem, UsageReply } from "../../lib/api/schema.js";

/** Same numbers as SPAN in backend/app/services/usage/periods.py. */
const SPAN = { day: 30, week: 12, month: 12 } as const;
const DAY_MS = 86_400_000;

export type Measure = "cost" | "tokens" | "requests";

export interface Part {
  profile: string;
  value: number;
}

export interface Bar {
  /** Date of the first day. */
  start: string;
  parts: Part[];
  total: number;
}

export function measured(item: PeriodItem, measure: Measure): number {
  if (measure === "cost") {
    return Number(item.cost_usd);
  }
  return measure === "tokens" ? item.tokens_in + item.tokens_out : item.requests;
}

function starts(since: string, period: UsageReply["period"]): string[] {
  const first = new Date(since);
  return Array.from({ length: SPAN[period] }, (_, index) => {
    const start =
      period === "month"
        ? Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + index, 1)
        : first.getTime() + index * DAY_MS * (period === "week" ? 7 : 1);
    return new Date(start).toISOString().slice(0, 10);
  });
}

export function bars(
  report: Pick<UsageReply, "since" | "period" | "series">,
  measure: Measure,
): Bar[] {
  return starts(report.since, report.period).map((start) => {
    const parts = report.series
      .filter((item) => new Date(item.start).toISOString().startsWith(start))
      .map((item) => ({ profile: item.model_profile_id, value: measured(item, measure) }));
    return { start, parts, total: parts.reduce((sum, { value }) => sum + value, 0) };
  });
}
