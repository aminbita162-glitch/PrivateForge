/** Alerts and health for the owner. The answer is asked for when the user does something: a
 * timer would keep an unattended session alive for ever. */

import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import * as api from "../../lib/api/endpoints.js";
import type { AdminHealthReply } from "../../lib/api/schema.js";

export const FRESH_MS = 60_000;

export function useHealth(): UseQueryResult<AdminHealthReply> {
  return useQuery({
    queryKey: ["admin-health"],
    queryFn: api.adminHealth,
    staleTime: FRESH_MS,
    refetchOnWindowFocus: true,
  });
}

export type Severity = "warning" | "critical";

export const SEVERITY_CLASS: Record<Severity, string> = { warning: "yellow", critical: "red" };
