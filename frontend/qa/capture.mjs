const demoOrigin =
  process.env.ISOLATED_DEMO === "1"
    ? "http://127.0.0.1:18765"
    : "http://127.0.0.1:8765";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
const phase = process.argv[2] || "final",
  root = "qa/output/" + phase;
mkdirSync(root, { recursive: true });
const browser = await chromium.launch();
const context = await browser.newContext({
  baseURL: demoOrigin,
  serviceWorkers: "block",
});
await context.route("**/*", (r) =>
  new URL(r.request().url()).origin === demoOrigin ? r.continue() : r.abort(),
);
const page = await context.newPage();
page.on("pageerror", (e) => console.error(e.message));
page.on("console", (m) => {
  if (m.type() === "error") console.error(m.text().slice(0, 110));
});
const widths =
  phase === "before" ? [1280] : [360, 390, 768, 1024, 1280, 1440, 1920];
async function shoot(name, all = false) {
  for (const width of all ? widths : [390, 1440]) {
    await page.setViewportSize({ width, height: width < 500 ? 844 : 940 });
    await page.evaluate(() => document.fonts.ready);
    if (
      await page.evaluate(
        () => document.documentElement.scrollWidth > innerWidth,
      )
    )
      console.error("Overflow", name, width);
    await page.screenshot({
      path: root + "/" + name + "-" + width + ".png",
      animations: "disabled",
      fullPage: true,
    });
  }
}
await page.goto("/_demo/mcp-callback");
if ((await page.locator("h1").textContent()) !== "Local MCP callback")
  throw Error("Local simulator required");
await page.goto("/");
await shoot("home", true);
await page.emulateMedia({ colorScheme: "dark" });
await shoot("night");
await page.emulateMedia({ colorScheme: "light" });
await page.goto("/signup");
await shoot("signup");
await page.goto("/login");
await shoot("login");
await page.fill("[name=email]", "publisher-demo@example.test");
await page.fill("[name=password]", "Demo-Only-2026!Orbit");
await page.locator("form button[type=submit]").last().click();
await page.waitForURL("**/dashboard");
await shoot("overview", true);
if (phase !== "before") {
  for (const [name, url] of Object.entries({
    queue: "/dashboard?view=queue",
    history: "/dashboard?view=history",
    integrations: "/dashboard?view=integrations",
    billing: "/billing",
    settings: "/account",
    pricing: "/pricing",
    onboarding: "/onboarding",
    consent: "/connect/linkedin",
    access: "/integrations/mcp",
    schedule: "/schedule",
    studio: "/dashboard?view=write",
  })) {
    await page.goto(url);
    if (name === "studio")
      await page.fill(
        "#post-text",
        "Every Friday we share one decision we changed our minds about.\n\nThis week, we cut our planning meeting to 20 minutes. The trick was writing down the decision before the meeting started.\n\nWhat would you try?",
      );
    await shoot(name, true);
  }
  await page.emulateMedia({ colorScheme: "dark" });
  await shoot("dark", true);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.click(".switch button:last-child");
  await shoot("proof");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.click(".switch button:first-child");
  await page.click("#publish-form button[type=submit]");
  await shoot("approval");
  await page.keyboard.press("Escape");
  await page.goto("/dashboard");
  await shoot("graphite");
}
await browser.close();
