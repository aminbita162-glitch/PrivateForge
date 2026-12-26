import { expectAccessible } from "../helpers/a11y.js";
import { newChat, send, settled } from "../helpers/chat.js";
import { confirmReauth, useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

/** Phase 15 D4 and D6: usage, system state and the privacy settings of the server. */

// A TOTP code can be used once, so a test may wait for the next one.
test.describe.configure({ timeout: 120_000 });

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
  await useOwnerSession(context);
});

test("the watchlist changes with a re-authentication and hides the word", async ({ page }) => {
  await page.goto("/settings");
  await page.getByRole("button", { name: "Add an entry" }).click();
  await page.getByLabel("Watchlist entry 1").fill("Zephyrine");
  await page.getByTestId("default-sensitivity").selectOption("PUBLIC");
  await expectAccessible(page);
  await page.getByRole("button", { name: "Save privacy settings" }).click();
  await confirmReauth(page);
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Watchlist entry 1")).toHaveValue("Zephyrine");
  await expect(page.getByTestId("default-sensitivity")).toHaveValue("PUBLIC");

  await newChat(page);
  await expect(page.locator("select.badge")).toHaveValue("PUBLIC");
  await send(page, "What does zephyrine mean?");
  await settled(page, 1);
  await page.getByRole("button", { name: "Show what is sent" }).click();
  const drawer = page.getByRole("complementary", { name: "What leaves this server" });
  await expect(drawer).toContainText("What does <CUSTOM_1> mean?");
});

test("usage shows budget, chart and quota", async ({ page }) => {
  await page.goto("/usage");
  await expect(page.getByTestId("budget-window")).toHaveCount(3);
  await expect(page.getByTestId("circuit")).toContainText("closed");
  await expect(page.getByTestId("usage-row").filter({ hasText: "Fast" })).toHaveCount(1);
  await expect(page.locator("svg.usage-chart rect").first()).toBeAttached();
  await page.getByRole("button", { name: "Tokens" }).click();
  await page.getByRole("button", { name: "Week" }).click();
  await expect(page.getByRole("img", { name: "Tokens by Week" })).toBeVisible();
  await expect(page.locator("svg.usage-chart g")).toHaveCount(12);
  await expectAccessible(page);

  await page.locator("input[name=quota]").fill("5");
  await page.getByRole("button", { name: "Set quota" }).click();
  await confirmReauth(page);
  await expect(page.getByTestId("quota")).toContainText("$5.0000");
  // A month has a cap of the whole quota, a day of 20 percent.
  await expect(page.getByTestId("budget-window").filter({ hasText: "Today" })).toContainText(
    "$1.0000",
  );
});

test("the system page shows health, keys and sessions", async ({ page }) => {
  await page.goto("/system");
  // Nobody runs scripts/alerts.sh for this stack, and the page says so.
  await expect(page.getByTestId("alert-banner")).toContainText("has not run");
  await expect(page.getByTestId("unlock-state")).toContainText("Unlocked");
  await expect(page.getByTestId("key").filter({ hasText: "DEK_GLOBAL" })).not.toHaveCount(0);
  await expect(page.getByTestId("external-providers")).toContainText("EXTERNAL_PROVIDER_DISABLED");
  await expect(page.locator("ul.sessions li", { hasText: "This device" })).toHaveCount(1);
  await expectAccessible(page);
});

test("an alert is on every page and in the list", async ({ page }) => {
  await page.route("**/api/v1/admin/health", async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as Record<string, unknown>;
    const now = new Date().toISOString();
    const items = [
      { code: "DISK_FULL", severity: "critical", detail: "91% used", since: now },
      { code: "BUDGET_80", severity: "warning", detail: "daily 80%", since: now },
    ];
    const alerts = { checked_at: now, stale: false, worst: "critical", items };
    await route.fulfill({ response, json: { ...body, alerts } });
  });
  await page.goto("/settings");
  const banner = page.getByTestId("alert-banner");
  await expect(banner).toContainText("The disk is almost full");
  await expect(banner).toHaveClass(/red/);
  await page.getByLabel("Dark").check();
  await banner.getByRole("button", { name: "Details" }).click();
  await expect(page).toHaveURL(/\/system$/);
  await expect(page.getByTestId("alert")).toHaveCount(2);
  await expect(page.getByTestId("alert").first()).toContainText("91% used");
  await expectAccessible(page);
});

test("the owner is warned until the escrow is confirmed", async ({ page }) => {
  await page.goto("/settings");
  const warning = page.getByTestId("escrow-warning");
  await expect(warning).toBeVisible();
  await page.getByLabel("Both copies exist and were checked").check();
  await page.getByRole("button", { name: "Save privacy settings" }).click();
  await confirmReauth(page);
  await expect(warning).toHaveCount(0);
  await page.reload();
  await expect(page.getByLabel("Both copies exist and were checked")).toBeChecked();
  await expect(warning).toHaveCount(0);
});

test("protected operations need the offline key first", async ({ page }) => {
  await page.goto("/system");
  const section = page.getByTestId("operations");
  await expect(section).toContainText("No offline key is registered");
  await section.locator("input[name=confirmation]").fill("PURGE EVERYTHING");
  await expect(section.getByRole("button", { name: "Request" })).toBeDisabled();
  await section.getByRole("combobox").selectOption("backup_policy");
  await expect(section.locator("input[name=keep_daily]")).toHaveValue("14");
  await expectAccessible(page);
});
