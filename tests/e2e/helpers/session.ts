import { randomBytes } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { BrowserContext, Cookie, Page } from "@playwright/test";
import { expect } from "@playwright/test";
import { codeAt, currentStep } from "./totp.js";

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
  /** Newest TOTP step the server has accepted (it refuses replays, C4). */
  totpStep: number;
  /** Cookies of the shared owner session and of a second one. */
  owner: Cookie[];
  second: Cookie[];
}

export function readState(): E2eState {
  const file = statePath("state.json");
  if (!existsSync(file)) {
    return { totpSecret: null, totpStep: 0, owner: [], second: [] };
  }
  return JSON.parse(readFileSync(file, "utf-8")) as E2eState;
}

export function updateState(change: Partial<E2eState>): void {
  const state = { ...readState(), ...change };
  writeFileSync(statePath("state.json"), JSON.stringify(state), { mode: 0o600 });
}

/** Hands values to `scripts/log_canary.sh`, which looks for them in every log. */
export function writeCanaries(canaries: Record<string, string>): void {
  writeFileSync(statePath("log-canaries.json"), JSON.stringify(canaries), { mode: 0o600 });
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

/** The English UI for every page of the context (Persian is the default). */
export async function useEnglish(context: BrowserContext): Promise<void> {
  await context.addInitScript(() => {
    // The blank start page has an opaque origin without storage.
    if (window.location.protocol === "https:") {
      window.localStorage.setItem("pf-prefs", JSON.stringify({ language: "en", theme: "light" }));
    }
  });
}

/** Reuses the session of 01-auth: logins are limited to 5 per minute (C4). */
export async function useOwnerSession(context: BrowserContext): Promise<void> {
  await context.addCookies(readState().owner);
}

/** A TOTP code the server has not seen yet; waits for the next step when needed. */
export async function freshCode(): Promise<string> {
  const { totpSecret, totpStep } = readState();
  if (totpSecret === null) {
    throw new Error("no TOTP secret: 01-auth.spec.ts must run first");
  }
  const step = Math.max(totpStep + 1, currentStep());
  // The server accepts one step of drift.
  await expect.poll(() => currentStep() + 1, { timeout: 65_000 }).toBeGreaterThanOrEqual(step);
  updateState({ totpStep: step });
  return codeAt(totpSecret, step);
}

/** Fills the re-authentication form. It replaces the token of the shared session. */
export async function confirmReauth(page: Page): Promise<void> {
  await page.locator('input[name="reauth_password"]').fill(env().ownerNewPassword);
  await page.locator('input[name="reauth_code"]').fill(await freshCode());
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(page.locator("form.reauth")).toHaveCount(0);
  updateState({ owner: await page.context().cookies() });
}

/** A new session through the API; the cookies land in the browser context. */
export async function apiLogin(context: BrowserContext): Promise<void> {
  const { baseUrl, ownerEmail, ownerNewPassword } = env();
  const headers = { Origin: baseUrl };
  const login = await context.request.post(`${baseUrl}/api/v1/auth/login`, {
    headers,
    data: { email: ownerEmail, password: ownerNewPassword },
  });
  expect(login.status()).toBe(200);
  const body = (await login.json()) as { token: string; totp_required: boolean };
  expect(body.totp_required).toBe(true);
  const second = await context.request.post(`${baseUrl}/api/v1/auth/login/totp`, {
    headers,
    data: { token: body.token, code: await freshCode() },
  });
  expect(second.status()).toBe(200);
}
