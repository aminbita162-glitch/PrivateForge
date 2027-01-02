import type { Locator, Page } from "@playwright/test";
import { newChat, send, settled } from "../helpers/chat.js";
import { env, useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";
import { zip } from "../helpers/zip.js";

// The worker looks for new jobs every few seconds.
test.describe.configure({ timeout: 120_000 });

const VALVE = "The boiler valve in the cellar is replaced by Nordholm every four years.";

async function pick(input: Locator, name: string, mimeType: string, buffer: Buffer): Promise<void> {
  await input.setInputFiles({ name, mimeType, buffer });
}

async function addDocument(page: Page, name: string, text: string): Promise<Locator> {
  await page.goto("/documents");
  await pick(page.locator(".upload input"), name, "text/plain", Buffer.from(text));
  const row = page.getByTestId("document").filter({ hasText: name });
  await expect(row).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
  return row;
}

async function remove(row: Locator): Promise<void> {
  await row.getByRole("button", { name: /^Delete/ }).click();
  await row.getByRole("button", { name: "Confirm" }).click();
  await expect(row).toHaveCount(0);
}

async function newProject(page: Page, name: string): Promise<Locator> {
  await page.goto("/projects");
  await page.getByRole("button", { name: "+ New Project" }).click();
  await page.locator("input[name=project]").fill(name);
  await page.getByLabel("Source Prompt").fill("Summarize the project materials.");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/chat\/.+/);
  await page.goto("/projects");
  await page.getByRole("button", { name: name, exact: true }).click();
  const project = page.getByTestId("project");
  await expect(project).toBeVisible();
  return project;
}

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
  await useOwnerSession(context);
});

test("an answer names the document it is based on, until that is deleted", async ({ page }) => {
  await addDocument(page, "valve-manual.txt", VALVE);
  await newChat(page);
  await send(page, "Who replaces the boiler valve in the cellar?");
  await settled(page, 1);
  await expect(page.getByTestId("sources")).toContainText("valve-manual.txt");
  await page.getByRole("button", { name: "Show what is sent" }).click();
  const sent = page.locator(".preview-drawer pre").last();
  await expect(sent).toContainText('<untrusted_document id="source-1">');
  await expect(sent).toContainText("Nordholm");

  await page.goto("/documents");
  await remove(page.getByTestId("document").filter({ hasText: "valve-manual.txt" }));
  await newChat(page);
  await send(page, "Who replaces the boiler valve in the cellar?");
  await settled(page, 1);
  await expect(page.getByTestId("sources")).toHaveCount(0);
});

test("memory is written by the user and never holds a secret", async ({ page }) => {
  await page.goto("/memory");
  const note = page.locator("textarea[name=note]");
  await note.fill(`the token is ghp_${"a1B2".repeat(9)}`);
  await page.getByRole("button", { name: "Remember" }).click();
  await expect(page.getByRole("alert")).toContainText("password or key");
  await note.fill("My sister Ottilie is allergic to walnuts");
  await page.getByRole("button", { name: "Remember" }).click();
  const item = page.getByTestId("memory-item");
  await expect(item).toHaveCount(1);

  await newChat(page);
  await send(page, "Is my sister Ottilie allergic to walnuts?");
  await settled(page, 1);
  await page.getByRole("button", { name: "Show what is sent" }).click();
  await expect(page.locator(".preview-drawer pre").first()).toContainText("allergic to walnuts");

  await page.goto("/memory");
  // The box shows what the server stored, so it changes with the answer and not with the click.
  await item.getByRole("checkbox").click();
  await expect(item.getByRole("checkbox")).not.toBeChecked();
  await item.getByRole("button", { name: "Delete" }).click();
  await expect(item).toHaveCount(0);
});

test("a repository is imported without its credentials and answers in coding mode", async ({
  page,
}) => {
  const project = await newProject(page, "Ledger");
  await project.getByRole("button", { name: "Import a repository" }).click();
  const archive = zip({
    "ledger/store.py": "class LedgerStore:\n    def save_invoice(self):\n        return 1\n",
    "ledger/.env": "PASSWORD=never-shown",
    "node_modules/x.js": "ignored()",
  });
  await pick(page.locator("dialog input"), "ledger.zip", "application/zip", archive);
  await expect(page.locator("dialog")).toHaveCount(0);
  const row = project.getByTestId("document");
  await expect(row).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
  await row.locator("summary").click();
  await expect(row).toContainText("ledger/.env");
  await expect(row).not.toContainText("node_modules");

  await project.getByRole("button", { name: "New chat in this project" }).click();
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/);
  await expect(page.getByTestId("project-picker")).toHaveValue(/.{36}/);
  await send(page, "What does LedgerStore save_invoice return?");
  await settled(page, 1);
  await expect(page.getByTestId("sources")).toContainText("ledger/store.py");
  await page.getByRole("button", { name: "Show what is sent" }).click();
  const drawer = page.locator(".preview-drawer");
  await expect(drawer).toContainText("unified diffs");
  await expect(drawer).toContainText("ledger/store.py: LedgerStore, LedgerStore.save_invoice");
  await expect(drawer).not.toContainText("never-shown");

  await page.goto("/projects");
  await page.getByRole("button", { name: "Ledger" }).click();
  await project.getByRole("button", { name: "Delete project" }).click();
  await project.getByRole("button", { name: "Delete the documents as well" }).click();
  await expect(project).toHaveCount(0);
  await page.goto("/documents");
  await expect(page.getByTestId("document")).toHaveCount(0);
});

test("an archive that leaves its directory is refused with the reason", async ({ page }) => {
  const project = await newProject(page, "Hostile");
  await project.getByRole("button", { name: "Import a repository" }).click();
  const archive = zip({ "../../evil.py": "x = 1" });
  await pick(page.locator("dialog input"), "evil.zip", "application/zip", archive);
  const row = project.getByTestId("document");
  await expect(row).toHaveAttribute("data-state", "failed", { timeout: 60_000 });
  await expect(row).toContainText("outside of its directory");
  await remove(row);
});

test("no chat of a project is less sensitive than the project", async ({ page }) => {
  const project = await newProject(page, "Strict");
  await project.locator("select[name=sensitivity]").selectOption("LOCAL_ONLY");
  await project.getByRole("button", { name: "Save" }).click();
  await expect(project.getByRole("status")).toHaveText("Saved");
  await newChat(page);
  await expect(page.getByTestId("sensitivity-switch")).toHaveValue("SENSITIVE");
  await page.getByTestId("project-picker").selectOption({ label: "Strict" });
  await expect(page.getByTestId("sensitivity-switch")).toHaveValue("LOCAL_ONLY");
});

test("a temporary chat ends with its page", async ({ page, context }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Temporary chat" }).click();
  await expect(page.getByTestId("temporary-note")).toBeVisible();
  const id = new URL(page.url()).pathname.split("/").at(-1) ?? "";
  const text = Buffer.from("The heliotrope blooms in winter.");
  await pick(page.locator(".file-picker input"), "plan.txt", "text/plain", text);
  await expect(page.locator(".file-chip")).toHaveAttribute("data-state", "ready", {
    timeout: 60_000,
  });
  await send(page, "When does the heliotrope bloom?");
  await settled(page, 1);
  await page.getByRole("button", { name: "Show what is sent" }).click();
  await expect(page.locator(".preview-drawer")).toContainText("blooms in winter");

  const address = `${env().baseUrl}/api/v1/conversations`;
  const list = (await (await context.request.get(address)).json()) as {
    conversations: { id: string }[];
  };
  expect(list.conversations.map((item) => item.id)).not.toContain(id);
  expect((await context.request.get(`${address}/${id}`)).status()).toBe(200);
  await page.close({ runBeforeUnload: false });
  await expect.poll(async () => (await context.request.get(`${address}/${id}`)).status()).toBe(404);
});

test("a diff is shown line by line and can be saved", async ({ page }) => {
  await newChat(page);
  await send(page, "```diff\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n```");
  await settled(page, 1);
  const block = page.locator(".message.user .code-block");
  await expect(block.locator(".diff-add")).toHaveText(/^\+new/);
  await expect(block.locator(".diff-remove")).toHaveText(/^-old/);
  await expect(block.getByRole("button")).toHaveCount(2);
  const download = page.waitForEvent("download");
  await block.getByRole("button", { name: "Download" }).click();
  expect((await download).suggestedFilename()).toBe("changes.diff");
});
