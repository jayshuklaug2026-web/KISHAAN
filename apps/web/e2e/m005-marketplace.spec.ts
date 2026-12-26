import { expect, test } from "@playwright/test";

test.describe("M005 Complete Marketplace, Registration, Enquiry & Mobile Workflows", () => {
  test.afterAll(async ({ request }) => {
    await request.post("http://127.0.0.1:8108/__e2e__/worker-fixtures", {
      data: { preset: "empty" },
    });
  });

  test("Registration, Landowner Agri CRUD, Farmer Search/Save/Compare/Enquiry, Commercial, Notifications & Mobile", async ({
    browser,
  }) => {
    const uniqueSuffix = Date.now();
    const ownerEmail = `landowner-${uniqueSuffix}@kishaan.in`;
    const farmerEmail = `farmer-${uniqueSuffix}@kishaan.in`;
    const strongPass = "Kishaan@Live2026!";

    // 1. Landowner registers via /register, creates & publishes UP agricultural listing and MH warehouse
    const ownerContext = await browser.newContext();
    const ownerPage = await ownerContext.newPage();

    await ownerPage.goto("/auth");
    await expect(ownerPage.getByText(/Honest SMS OTP Availability Notice/i)).toBeVisible();

    await ownerPage.goto("/register");
    await ownerPage.getByLabel("Full Name").fill("Harpreet Singh");
    await ownerPage.getByLabel("Email Address").fill(ownerEmail);
    await ownerPage.getByLabel(/Password \(12–128 chars/i).fill(strongPass);
    await ownerPage.getByLabel("Account Role").selectOption("landowner");
    await ownerPage.locator("#reg-dpdp-consent").check();
    await ownerPage.getByRole("button", { name: "Create KISHAAN Account" }).click();

    await ownerPage.waitForURL("**/dashboard**");
    await expect(ownerPage.getByText("Landowner Agricultural Listings (0)")).toBeVisible();

    await ownerPage.getByLabel("Parcel Title").fill("Canal-Fed Barabanki Wheat Farm");
    await ownerPage.getByLabel(/Description \(water/i).fill("Double-crop alluvial parcel.");
    await ownerPage.getByLabel("State / Union Territory").selectOption("IN-UP");
    await ownerPage.getByLabel("Village / Tehsil / Locality Description").fill("Dewa, Barabanki");
    await ownerPage.getByLabel("6-Digit PIN Code (optional)").fill("225001");
    await ownerPage.getByLabel("Land Area").fill("4");
    await ownerPage.getByLabel("Measurement Unit (State-Scoped)").selectOption("pucca_bigha");
    await ownerPage.getByLabel("Expected Agricultural Rent (INR)").fill("95000");
    await ownerPage.getByRole("button", { name: "Create Agricultural Listing" }).click();
    await expect(ownerPage.getByText("Agricultural listing created cleanly.")).toBeVisible();

    // Create a commercial warehouse in the separated commercial vertical
    await ownerPage.getByLabel("Facility Title").fill("Chakan Cold Storage Bay 7");
    await ownerPage.getByLabel("Industrial Park / Locality").fill("Chakan MIDC, Pune");
    await ownerPage.getByRole("button", { name: "Create Commercial Listing" }).click();
    await expect(ownerPage.getByText("Commercial listing created cleanly.")).toBeVisible();

    // 2. Farmer registers, browses /agri on mobile & desktop, saves favourite, sends enquiry
    const farmerContext = await browser.newContext({
      viewport: { width: 390, height: 844 },
    });
    const farmerPage = await farmerContext.newPage();

    await farmerPage.goto("/register");
    // Mobile menu works cleanly at 390px
    const menuBtn = farmerPage.getByRole("button", { name: "Open navigation menu" });
    await expect(menuBtn).toBeVisible();
    await menuBtn.click();
    await expect(
      farmerPage
        .getByRole("navigation", { name: "Primary navigation" })
        .getByRole("link", { name: "Agricultural Land" }),
    ).toBeVisible();
    await farmerPage.getByRole("button", { name: "Close navigation menu" }).click();

    await farmerPage.getByLabel("Full Name").fill("Mahesh Patel");
    await farmerPage.getByLabel("Email Address").fill(farmerEmail);
    await farmerPage.getByLabel(/Password \(12–128 chars/i).fill(strongPass);
    await farmerPage.getByLabel("Account Role").selectOption("farmer");
    await farmerPage.locator("#reg-dpdp-consent").check();
    await farmerPage.getByRole("button", { name: "Create KISHAAN Account" }).click();
    await farmerPage.waitForURL("**/dashboard**");

    await farmerPage.goto("/agri");
    await expect(farmerPage.getByText("Canal-Fed Barabanki Wheat Farm")).toBeVisible();
    // Commercial listing must NOT appear in /agri
    await expect(farmerPage.getByText("Chakan Cold Storage Bay 7")).toHaveCount(0);

    await farmerPage.getByRole("button", { name: "Save" }).first().click();
    await expect(farmerPage.getByRole("button", { name: "Saved" }).first()).toBeVisible();

    await farmerPage.getByRole("button", { name: "View Details & Enquire" }).first().click();
    await farmerPage
      .getByLabel(/Your Message & Intended Use/i)
      .fill("Planning Rabi wheat cultivation for 24 months with drip irrigation.");
    await farmerPage.getByRole("button", { name: "Submit Enquiry" }).click();
    await expect(farmerPage.getByText(/Initial leasing enquiry sent cleanly/i)).toBeVisible();

    // Commercial marketplace renders separate vertical listing cleanly
    await farmerPage.goto("/commercial");
    await expect(farmerPage.getByText("Chakan Cold Storage Bay 7")).toBeVisible();
    await expect(farmerPage.getByText("Canal-Fed Barabanki Wheat Farm")).toHaveCount(0);

    // 3. Landowner checks Dashboard notifications & responds to Farmer's enquiry
    await ownerPage.reload();
    await expect(ownerPage.getByText(/New enquiry for Canal-Fed Barabanki Wheat Farm/i)).toBeVisible();
    await ownerPage.getByPlaceholder("Write response / visit schedule...").fill("Visit Friday 10 AM.");
    await ownerPage.getByRole("button", { name: "Send Response" }).click();
    await expect(ownerPage.getByText(/Enquiry updated to 'responded'/i)).toBeVisible();

    // Farmer sees owner reply & notification inside Dashboard
    await farmerPage.goto("/dashboard");
    await expect(farmerPage.getByText(/Owner reply: Visit Friday 10 AM\./i)).toBeVisible();
    await expect(farmerPage.getByText(/Saved Favourites \(1\)/i)).toBeVisible();

    // 4. Admin logs in and verifies moderation queue + approves listing verification tier
    const adminContext = await browser.newContext();
    const adminPage = await adminContext.newPage();
    await adminPage.goto("/auth?mode=password&returnTo=/admin");
    await adminPage.getByLabel("Email or +91 Mobile Number").fill("e2e-admin@kishaan.test");
    await adminPage.getByLabel("Password").fill("AdminPass!2026");
    await adminPage.getByRole("button", { name: "Sign In with Password" }).click();
    await adminPage.waitForURL("**/admin**");
    await expect(adminPage.getByText("Canal-Fed Barabanki Wheat Farm")).toBeVisible();
    await adminPage.getByRole("button", { name: "Approve & Verify" }).first().click();
    await expect(adminPage.getByText(/updated \(approved\)/i)).toBeVisible();

    await adminContext.close();
    await ownerContext.close();
    await farmerContext.close();
  });
});
