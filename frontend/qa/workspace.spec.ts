const demoOrigin =
  process.env.ISOLATED_DEMO === "1"
    ? "http://127.0.0.1:18765"
    : "http://127.0.0.1:8765";
import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { mkdirSync } from "node:fs";
import { randomUUID, createHash, randomBytes } from "node:crypto";
const origin = demoOrigin;
const password = "Demo-Only-2026!Orbit";
const out = "qa/output/flows";
mkdirSync(out, { recursive: true });
async function guard(page: Page) {
  await page
    .context()
    .route("**/*", (r) =>
      new URL(r.request().url()).origin === origin ? r.continue() : r.abort(),
    );
  await page.goto("/_demo/mcp-callback");
  await expect(page.locator("h1")).toHaveText("Local MCP callback");
}
test.beforeEach(async ({ page }) => guard(page));
async function login(
  page: Page,
  email = "publisher-demo@example.test",
  pass = password,
  path = "/login",
) {
  await page.goto(path);
  await page.fill("#email", email);
  await page.fill("#password", pass);
  await page.click("main button[type=submit]");
}
const shot = (p: Page, name: string) =>
  p.screenshot({ path: out + "/" + name + ".png", fullPage: true });
test("public sample, invalid credentials, keyboard and mobile theme", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/");
  await page.click(".public-menu");
  await expect(page.locator("#product-links")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#product-links")).not.toBeVisible();
  await page.fill("#post-text", "<b>plain</b>");
  await page.click(".switch button:last-child");
  await expect(page.locator("#post-preview")).toBeVisible();
  await expect(page.locator("#post-preview")).toHaveText("<b>plain</b>");
  await expect(page.locator("main form")).toHaveCount(0);
  await login(page, "invalid@example.test");
  await expect(page.getByRole("alert")).toBeVisible();
  await shot(page, "error");
  await login(page);
  await page.locator("#menu").focus();
  await page.keyboard.press("Enter");
  await page.click('a[href="/account"]');
  await page.check("[value=dark]");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.click("#menu");
  await page.keyboard.press("Escape");
  await expect(page.locator("#menu")).toBeFocused();
});
test("synthetic Pro history, billing and calendar", async ({ page }) => {
  await login(page);
  await page.goto("/billing");
  await expect(page.locator("main")).toContainText("Pro");
  await expect(page.locator("main")).toContainText("No real charges");
  await expect(page.locator("main")).toContainText("Payment history");
  await expect(page.locator("tbody tr").first()).toContainText("Pro");
  await page.goto("/dashboard?view=history");
  await page.fill("#query", "no-match-" + randomUUID());
  await expect(page.locator("#results")).toContainText("No matching");
  await page.fill("#query", "");
  await page.selectOption("#status", "published");
  await expect(page.locator("article:visible").first()).toContainText(
    "Published",
  );
  await page.goto("/dashboard?view=queue");
  await page.click("#later-week");
  await expect(page.locator("#week>div")).toHaveCount(7);
});
test("disposable member publishing, worker, cancellation, OAuth, security and deletion", async ({
  page,
  browser,
}) => {
  const email = randomUUID() + "@example.test";
  await login(page, email, password, "/signup");
  await expect(page.locator("main")).toContainText("Free plan");
  await shot(page, "empty");
  await page.click('main a[href="/connect/linkedin"]');
  await page.click("[name=consent]");
  await expect(page.locator("main")).toContainText("Demo LinkedIn member");
  const write = async (text: string) => {
    await page.goto("/dashboard?view=write");
    await page.fill("#post-text", text);
    await expect(page.locator("#post-preview")).toHaveText(text);
  };
  await write("Only after approval");
  await page.click("#publish-form button");
  await expect(page.locator("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#publish-form button")).toBeFocused();
  await page.click("#publish-form button");
  await page.click("dialog [value=yes]");
  await expect(page.locator("main")).toContainText(
    "Your LinkedIn post was published successfully.",
  );
  const schedule = async (text: string, delay: number) => {
    await write(text);
    await page.check("#later");
    await page.fill(
      "#schedule-time",
      new Date(Date.now() + delay).toISOString().slice(0, 16),
    );
    await page.check("[name=confirm_schedule]");
    await page.click("#publish-form button");
    await page.click("dialog [value=yes]");
    await expect(page.locator("main")).toContainText("Post scheduled");
  };
  await schedule("Cancel this", 86400000);
  await page.click('article a:text("Edit")');
  await page.fill("#post-text", "Revised schedule");
  await page.check("[name=confirm_schedule]");
  await page.click("#publish-form button");
  await page.click("dialog [value=yes]");
  await expect(page.locator("main")).toContainText("Revised schedule");
  await page.click("article button.danger");
  await page.click("dialog [value=yes]");
  await expect(page.locator("main")).toContainText("Schedule cancelled");
  await schedule("Worker delivery", 71000);
  const verifier = randomBytes(40).toString("base64url");
  const resource = origin + "/mcp",
    client_id = "local-demo-client",
    redirect_uri = origin + "/_demo/mcp-callback";
  const params = new URLSearchParams({
    client_id,
    resource,
    redirect_uri,
    response_type: "code",
    code_challenge_method: "S256",
    code_challenge: createHash("sha256").update(verifier).digest("base64url"),
    state: "demo",
    scope: "linkedin:read linkedin:write",
  });
  await page.goto("/authorize?" + params);
  await shot(page, "mcp-consent");
  await page.click("[name=approve]");
  await page.waitForURL("**/_demo/mcp-callback?**");
  const code = new URL(page.url()).searchParams.get("code")!;
  const exchange = async (form: Record<string, string>) => {
    const response = await page.request.post(origin + "/token", {
      form,
      maxRedirects: 0,
    });
    expect(response.status()).toBe(200);
    return response.json();
  };
  const first = await exchange({
    client_id,
    resource,
    redirect_uri,
    grant_type: "authorization_code",
    code,
    code_verifier: verifier,
  });
  const next = await exchange({
    client_id,
    grant_type: "refresh_token",
    refresh_token: first.refresh_token,
  });
  expect(
    Boolean(next.refresh_token && next.refresh_token !== first.refresh_token),
  ).toBe(true);
  await page.goto("/integrations/mcp");
  await page.click("main button");
  await page.click("dialog [value=yes]");
  await expect(page.locator("main")).toContainText("No active MCP");
  await expect
    .poll(
      async () => {
        await page.goto("/dashboard?view=history");
        return page
          .locator("article")
          .filter({ hasText: "Worker delivery" })
          .innerText({ timeout: 600 })
          .catch(() => "");
      },
      { timeout: 93000, intervals: [3000] },
    )
    .toContain("Published");
  const other = await browser.newPage({
    baseURL: origin,
    serviceWorkers: "block",
  });
  await guard(other);
  await login(other, email);
  await other.waitForURL("**/dashboard");
  await page.goto("/account");
  const download = page.waitForEvent("download");
  await page.click('form[action="/account/export"] button');
  expect((await download).suggestedFilename()).toBe(
    "social-publisher-data.json",
  );
  await page.fill("[name=old]", password);
  await page.fill("[name=new]", password + "2");
  await page.click('form[action="/account/password"] button');
  await page.waitForURL("**/account");
  await other.goto("/dashboard");
  await expect(other).toHaveURL(origin + "/login");
  await other.close();
  await page.fill("[name=password]", password + "2");
  await page.fill("[name=confirmation]", "DELETE");
  await page.click('form[action="/account/delete"] button');
  await shot(page, "delete");
  await page.click("dialog [value=yes]");
  await expect(page).toHaveURL(origin + "/");
});
test("WCAG automated checks and deterministic same-session screenshots", async ({
  page,
}) => {
  const failures: string[] = [];
  for (const url of [
    "/",
    "/login",
    "/signup",
    "/dashboard",
    "/dashboard?view=write",
    "/dashboard?view=queue",
    "/dashboard?view=history",
    "/dashboard?view=integrations",
    "/account",
    "/billing",
    "/pricing",
    "/onboarding",
    "/schedule",
    "/integrations/mcp",
    "/connect/linkedin",
  ]) {
    if (url === "/dashboard") await login(page);
    const response = await page.goto(url);
    expect(response?.status()).toBe(200);
    await expect(page).toHaveURL(origin + url);
    await page.evaluate(() => document.fonts.ready);
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      for (const v of results.violations)
        failures.push(
          [
            url,
            colorScheme,
            v.id,
            v.nodes[0].target,
            v.nodes[0].failureSummary,
          ].join(" "),
        );
    }
    if (url === "/" || url.endsWith("write")) {
      const screenshot = await page.screenshot();
      expect(screenshot.equals(await page.screenshot())).toBe(true);
    }
  }
  expect(failures).toEqual([]);
});

test("validation, loading feedback and safe preview", async ({ page }) => {
  await login(page);
  await page.goto("/dashboard?view=write");
  await page.fill("#post-text", "   ");
  await page.click("#publish-form button");
  await expect(page.locator("dialog")).not.toBeVisible();
  await page.fill("#post-text", "a".repeat(3001));
  await expect(page.locator("#character-count")).toHaveClass(/error/);
  await page.click("#publish-form button");
  await expect(page.locator("dialog")).not.toBeVisible();
  await page.goto("/account");
  await page.route("**/account/password", (r) => r.abort());
  await page.fill("[name=old]", "invalid-synthetic");
  await page.fill("[name=new]", "synthetic-invalid-password");
  await page.evaluate(() => {
    const f = document.querySelector('form[action="/account/password"]')!;
    f.addEventListener("submit", (e) => e.preventDefault(), { once: true });
  });
  await page.click('form[action="/account/password"] button');
  await expect(
    page.locator('form[action="/account/password"]'),
  ).toHaveAttribute("aria-busy", "true");
});
