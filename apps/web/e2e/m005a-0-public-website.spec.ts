import { expect, test } from "@playwright/test";

test.describe("M005A-0 Public Website Routes & Responsive Navigation", () => {
  test("renders /, /about, /how-it-works, /faq, and /contact with working links and mobile menu", async ({
    browser,
  }) => {
    const context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    const page = await context.newPage();
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];

    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(err.message));

    try {
      for (const [path, heading] of [
        ["/", /India's AI-Powered Land Intelligence & Utilisation Marketplace/i],
        ["/about", /Building a Trustworthy, Pan-India Land Intelligence/i],
        ["/how-it-works", /How KISHAAN Connects Land, Farmers, and Businesses/i],
        ["/contact", /Contact & Support Pathways/i],
        ["/faq", /Frequently Asked Questions/i],
      ] as const) {
        const res = await page.goto(path, { waitUntil: "networkidle" });
        expect(res).not.toBeNull();
        expect(res!.status()).toBe(200);
        await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
      }

      // Interactive FAQ disclosure works in real browser
      await page
        .getByText("Why does KISHAAN require State or District scope for units like Bigha?")
        .click();
      await expect(
        page.getByText(/KISHAAN refuses to guess a single national Bigha factor/i),
      ).toBeVisible();

      // Navigate via Footer link from /faq -> /contact
      await page
        .getByRole("contentinfo")
        .getByRole("link", { name: "Contact & Support" })
        .click();
      await page.waitForURL("**/contact");
      await expect(page.getByText("Honest Channel Availability Notice")).toBeVisible();

      // Mobile viewport (375x812): hamburger toggle exposes primary nav cleanly
      await page.setViewportSize({ width: 375, height: 812 });
      const navToggle = page.getByRole("button", { name: "Open navigation menu" });
      await expect(navToggle).toBeVisible();
      await navToggle.click();
      await expect(page.getByRole("button", { name: "Close navigation menu" })).toBeVisible();
      await page
        .getByRole("navigation", { name: "Primary navigation" })
        .getByRole("link", { name: "About" })
        .click();
      await page.waitForURL("**/about");
      await expect(
        page.getByRole("heading", { level: 1, name: /Building a Trustworthy/i }),
      ).toBeVisible();

      expect(consoleErrors).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });
});
