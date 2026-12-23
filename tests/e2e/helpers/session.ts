import { randomBytes } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { APIRequestContext, BrowserContext } from "@playwright/test";
import { expect, request } from "@playwright/test";
import { totp } from "./totp.js";

export interface E2eEnv {
  baseUrl: string;
  ownerEmail: string;
  ownerOneTime: string;
  ownerNewPassword: string;
}

/** Directory written by `scripts/e2e.sh bootstrap`; it is recreated for every new stack. */
function statePath(name: string): string {
  const directory = process.env.PF_E2E_STATE;
  if (directory === undefined) {
    throw new Error("PF_E2E_STATE unset (run the suite through scripts/e2e.sh test)");
  }
  return join(directory, name);
}

export interface E2eState {
  totpSecret: string | null;
}

export function readState(): E2eState {
  const file = statePath("state.json");
  if (!existsSync(file)) {
    return { totpSecret: null };
  }
  return JSON.parse(readFileSync(file, "utf-8")) as E2eState;
}

export function writeState(state: E2eState): void {
  writeFileSync(statePath("state.json"), JSON.stringify(state), { mode: 0o600 });
}

/** Synthetic password of the test owner (R-069), generated once per stack. */
function ownerPassword(): string {
  const file = statePath("new-password");
  if (!existsSync(file)) {
    writeFileSync(file, `${randomBytes(16).toString("hex")}Aa1!`, { mode: 0o600 });
  }
  return readFileSync(file, "utf-8");
}

export function env(): E2eEnv {
  const baseUrl = process.env.PF_BASE_URL;
  const ownerEmail = process.env.PF_OWNER_EMAIL;
  if (baseUrl === undefined || ownerEmail === undefined) {
    throw new Error("PF_BASE_URL/PF_OWNER_EMAIL unset");
  }
  return {
    baseUrl,
    ownerEmail,
    ownerOneTime: readFileSync(statePath("one-time"), "utf-8").trim(),
    ownerNewPassword: ownerPassword(),
  };
}

/** Log in through the API; cookies land in the context (context.request shares
 * the cookie jar with the browser context). */
export async function apiLogin(
  context: BrowserContext,
  email: string,
  password: string,
): Promise<void> {
  const req = context.request;
  const login = await req.post(`${env().baseUrl}/api/v1/auth/login`, {
    data: { email, password },
  });
  expect(login.status()).toBe(200);
  const body = (await login.json()) as { token: string; totp_required: boolean };
  const totpStep = await req.post(`${env().baseUrl}/api/v1/auth/login/totp`, {
    data: body.totp_required
      ? { token: body.token, code: totp(readState().totpSecret ?? "") }
      : { token: body.token },
  });
  expect(totpStep.status()).toBe(200);
}

/** A logged-in request context (for API-level assertions). */
export async function apiContext(): Promise<APIRequestContext> {
  return request.newContext({
    baseURL: env().baseUrl,
    ignoreHTTPSErrors: true,
  });
}