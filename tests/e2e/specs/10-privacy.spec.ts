import AxeBuilder from "@axe-core/playwright";
import { createHash } from "node:crypto";
import { newChat, send, settled } from "../helpers/chat.js";
import { useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

const MAIL = "sara@example.org";

interface Preview {
  external: boolean;
  payload_sha256: string;
  turns: { role: string; content: string }[];
}
interface Audit {
  chain_ok: boolean;
  items: { payload_sha256: string; verified: boolean; status: string }[];
}

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
  await useOwnerSession(context);
});

test("a secret is removed, the preview equals the audited payload (G19)", async ({ page }) => {
  // Built at runtime: a token in a real format does not belong into the repository.
  const token = `ghp_${"a1B2".repeat(9)}`;
  await newChat(page);
  await send(page, `key ${token}, write to ${MAIL}`);
  await settled(page, 1);
  await expect(page.getByTestId("privacy-banner")).toContainText("A secret was detected");
  await expect(page.locator(".message.user")).toContainText("[SECRET:");
  await expect(page.locator(".message.user")).toContainText(MAIL);
  await expect(page.locator("body")).not.toContainText(token);

  const reply = page.waitForResponse((response) => response.url().endsWith("/egress-preview"));
  await page.getByRole("button", { name: "Show what is sent" }).click();
  const preview = (await (await reply).json()) as Preview;
  const drawer = page.getByRole("complementary", { name: "What leaves this server" });
  await expect(drawer).toContainText("<EMAIL_1>");
  await expect(drawer).not.toContainText(MAIL);
  await expect(drawer).toContainText(preview.payload_sha256);

  // The hash belongs to the shown text: the canonical payload is rebuilt from the drawer
  // with the values of the "Fast" profile in scripts/e2e.sh.
  const shown = await drawer.locator("pre").allTextContents();
  expect(shown).toEqual(preview.turns.map(({ content }) => content));
  const canonical = JSON.stringify({
    api_flavor: "responses",
    max_output_tokens: 1024,
    model_id: "mock-model",
    reasoning: false,
    turns: preview.turns.map(({ role }, index) => [role, shown[index]]),
  });
  expect(createHash("sha256").update(canonical).digest("hex")).toBe(preview.payload_sha256);

  const audit = page.waitForResponse((response) => response.url().endsWith("/egress-audit"));
  await page.getByRole("button", { name: "Egress audit" }).click();
  const { chain_ok, items } = (await (await audit).json()) as Audit;
  expect(chain_ok).toBe(true);
  expect(items[0]).toMatchObject({
    payload_sha256: preview.payload_sha256,
    verified: true,
    status: "ALLOWED",
  });
  await expect(page.getByTestId("chain-state")).toContainText("The chain is intact");
  await expect(page.locator(".egress-page tbody .badge").first()).toHaveText("Verified");
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations.filter(({ impact }) => impact === "critical")).toEqual([]);
});

test("the sensitivity is raised to local only and nothing leaves", async ({ page }) => {
  await newChat(page);
  const level = page.getByTestId("sensitivity-switch");
  await expect(level.locator("option")).toHaveText(["Sensitive", "Local only"]);
  await level.selectOption({ label: "Local only" });
  await expect(level).toBeDisabled();
  await expect(level.locator("option")).toHaveText(["Local only"]);
  await send(page, `write to ${MAIL}`);
  await expect(page.locator(".chat-main .error")).toContainText("PROVIDER_UNAVAILABLE");
  await page.getByRole("button", { name: "Show what is sent" }).click();
  await expect(page.locator(".preview-drawer")).toContainText("Nothing leaves this server");
});
