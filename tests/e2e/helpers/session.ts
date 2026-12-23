import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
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

const STATE_FILE = join(tmpdir(), "pf-e2e-state.json");

export interface E2eState {
  totpSecret: string | null;
}

export function readState(): E2eState {
  if (!existsSync(STATE_FILE)) {
    return { totpSecret: null };
  }
  return JSON.parse(readFileSync(STATE_FILE, "utf-8")) as E2eState;
}

export function writeState(state: E2eState): void {
  writeFileSync(STATE_FILE, JSON.stringify(state));
}

export function env(): E2eEnv {
  const baseUrl = process.env.PF_BASE_URL;
  const ownerEmail = process.env.PF_OWNER_EMAIL;
  const oneTime = process.env.PF_OWNER_ONE_TIME;
  const newPassword = process.env.PF_OWNER_NEW_PASSWORD;
  if (
    baseUrl === undefined ||
    ownerEmail === undefined ||
    oneTime === undefined ||
    newPassword === undefined
  ) {
    throw new Error("PF_BASE_URL/PF_OWNER_EMAIL/PF_OWNER_ONE_TIME/PF_OWNER_NEW_PASSWORD unset");
  }
  return { baseUrl, ownerEmail, ownerOneTime: oneTime, ownerNewPassword: newPassword };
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