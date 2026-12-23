import { test as base, expect } from "@playwright/test";

const VIOLATION = /pf-csp-violation|content security policy|trusted ?types?|trustedhtml|trustedscript/i;

/** G14: every test of the suite fails on a CSP or Trusted Types violation and on
 * a script dialog. The violation event and the browser console are both watched. */
export const test = base.extend<{ violations: string[] }>({
  violations: [
    async ({ context }, use) => {
      const violations: string[] = [];
      await context.addInitScript(() => {
        document.addEventListener("securitypolicyviolation", (event) => {
          console.error(`pf-csp-violation ${event.violatedDirective} ${event.blockedURI}`);
        });
      });
      context.on("console", (message) => {
        if (VIOLATION.test(message.text())) {
          violations.push(message.text());
        }
      });
      context.on("weberror", (error) => {
        violations.push(`page error: ${String(error.error())}`);
      });
      context.on("dialog", (dialog) => {
        violations.push(`dialog: ${dialog.message()}`);
        void dialog.dismiss();
      });
      await use(violations);
      expect(violations).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
