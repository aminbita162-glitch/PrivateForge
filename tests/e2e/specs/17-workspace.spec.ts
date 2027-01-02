import { readFile } from "node:fs/promises";
import { expect, test } from "../helpers/test.js";
import { send, settled } from "../helpers/chat.js";
import { useOwnerSession } from "../helpers/session.js";

test("creates a project chat, archives a file and a response, and shows settings and usage", async ({
  page,
  context,
}) => {
  test.setTimeout(120_000);
  await context.addInitScript(() => {
    if (window.location.protocol === "https:" && window.localStorage.getItem("pf-prefs") === null) {
      window.localStorage.setItem("pf-prefs", JSON.stringify({ language: "en" }));
    }
  });
  await useOwnerSession(context);
  await page.goto("/");

  const toggle = page.getByRole("button", { name: "Workspace menu" });
  const menu = page.getByRole("navigation", { name: "Workspace menu" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(menu.getByRole("link", { name: "Chats" })).toBeVisible();
  await menu.getByRole("link", { name: "Projects" }).click();
  await expect(menu).toBeHidden();

  const name = "Workspace notes";
  const prompt = "Keep these notes for the workspace.\nUse the attached file when asked.";
  await page.getByRole("button", { name: "+ New Project" }).click();
  await page.getByRole("textbox", { name: "Name of the project" }).fill(name);
  await page.getByRole("textbox", { name: "Source Prompt" }).fill(prompt);
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/);
  await expect(page.locator(".message.user").first()).toContainText("Keep these notes");
  await expect(page.locator(".message.user").first()).toContainText("Use the attached file");
  const chatUrl = page.url();

  const filename = "workspace-notes.txt";
  await page.locator('.composer input[type="file"]').setInputFiles({
    name: filename,
    mimeType: "text/plain",
    buffer: Buffer.from("The workspace has an agenda for Tuesday."),
  });
  await expect(page.locator(".attachments .file-chip").filter({ hasText: filename }))
    .toHaveAttribute("data-state", "ready", { timeout: 60_000 });
  await send(page, "What is in the workspace file?");
  await settled(page, 1);

  await page.getByText("Project archive", { exact: true }).click();
  const candidates = page.getByRole("list", { name: "Files and responses in this chat" });
  await candidates.getByRole("listitem").filter({ hasText: filename })
    .getByRole("button", { name: "Save to archive" }).click();
  const saved = page.getByRole("list", { name: "Saved items" });
  const archivedFile = saved.getByRole("listitem").filter({ hasText: filename });
  await expect(archivedFile.getByRole("button", { name: "Download" }))
    .toBeEnabled({ timeout: 60_000 });
  await candidates.getByRole("listitem").filter({ hasText: "Response 1" })
    .getByRole("button", { name: "Save to archive" }).click();
  await expect(saved.getByRole("listitem").filter({ hasText: /response-.*\.json/ })).toBeVisible();

  await toggle.click();
  await menu.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("radio", { name: "Persian" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "Spanish" })).toBeVisible();
  await page.getByRole("radio", { name: "German" }).check();
  await page.reload();
  await expect(page.getByRole("radio", { name: "German" })).toBeChecked();
  await expect(page.locator("html")).toHaveAttribute("lang", "de");

  await toggle.click();
  await menu.getByRole("link", { name: "Usage" }).click();
  await expect(page.getByRole("heading", { name: "Credit usage" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Data usage" })).toBeVisible();
  await expect(page.getByText(/Stored file data: [1-9][0-9,]* bytes/)).toBeVisible();

  await page.goto(chatUrl);
  await page.getByText("Project archive", { exact: true }).click();
  await expect(archivedFile).toBeVisible();
  const download = page.waitForEvent("download");
  await archivedFile.getByRole("button", { name: "Download" }).click();
  const result = await download;
  expect(result.suggestedFilename()).toBe(filename);
  expect(await readFile(await result.path(), "utf8")).toBe("The workspace has an agenda for Tuesday.");

  await page.goto("/projects");
  await page.getByRole("button", { name: "+ New Project" }).click();
  await page.getByRole("textbox", { name: "Name of the project" }).fill("Separate workspace");
  await page.getByRole("textbox", { name: "Source Prompt" }).fill("Start a separate workspace.");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByText("Project archive", { exact: true }).click();
  await expect(page.getByText("This project archive is empty.")).toBeVisible();
});
