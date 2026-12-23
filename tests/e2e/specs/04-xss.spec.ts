import { readFileSync } from "node:fs";
import { join } from "node:path";
import { newChat, send, settled } from "../helpers/chat.js";
import { useEnglish, useOwnerSession } from "../helpers/session.js";
import { expect, test } from "../helpers/test.js";

const corpus = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "corpora", "markdown_xss.json"), "utf8"),
) as { payloads: string[] };

/** Payloads per message: the message rate limit is 30 per minute (C4). */
const GROUP = 4;

test.beforeEach(async ({ context }) => {
  await useEnglish(context);
  await useOwnerSession(context);
});

/** ADD-29 through the real UI: no active element, event handler, style or
 * unsafe URL survives; the shared guard also fails on any dialog or violation. */
test("markdown XSS corpus renders inert", async ({ page }) => {
  test.setTimeout(120_000);
  await newChat(page);
  let sent = 0;
  for (let start = 0; start < corpus.payloads.length; start += GROUP) {
    const group = corpus.payloads.slice(start, start + GROUP);
    sent += 1;
    // The marker proves that this very message was rendered.
    await send(page, [...group, `marker-${String(sent)}`].join("\n\n"));
    await settled(page, sent);
    const body = page.locator(".message.user").nth(sent - 1).locator(".markdown");
    await expect(body).toContainText(`marker-${String(sent)}`);
    const unsafe = await body.evaluate((node) => {
      const active = "script,svg,img,iframe,style,form,link,meta,input,object,embed,base";
      const found = [...node.querySelectorAll(active)].map((element) => element.outerHTML);
      for (const element of node.querySelectorAll("*")) {
        for (const { name, value } of element.attributes) {
          const link = name === "href" && /^(https?:|mailto:)/i.test(value);
          if (name.startsWith("on") || ["style", "src", "background"].includes(name)) {
            found.push(element.outerHTML);
          } else if (name === "href" && !link) {
            found.push(element.outerHTML);
          }
        }
      }
      return found;
    });
    expect(unsafe, group.join(" | ")).toEqual([]);
  }
});
