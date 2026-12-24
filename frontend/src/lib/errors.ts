/** Texts for the error codes of the API; an unknown code is shown as it is. */

import type { TFunction } from "i18next";
import { ApiError } from "./api/client.js";

export function errorText(t: TFunction, error: unknown): string {
  const code = error instanceof ApiError ? error.code : "UNKNOWN";
  return t(`errors.${code}`, { defaultValue: t("errors.other", { code }) });
}
