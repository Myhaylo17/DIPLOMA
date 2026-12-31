/**
 * Guests and accounts, on the real API: what a guest can do, how a person signs up and in, and that
 * nobody sees the workspace of somebody else (ADR-0028, ADR-0029). The code comes from the console sender. Google and
 * Facebook are never asked: their part of the way is played by the test.
 */
import { type Browser, expect, type Page, test } from "@playwright/test";
import {
  newAddress,
  readCode,
  requestCode,
  signInByApi,
  signInByWindow,
  signInWindow,
  signOut,
} from "./auth";
import { check, open, watchConsole } from "./helpers";

const BUILD_MS = 120_000;
test.describe.configure({ timeout: 2 * BUILD_MS });

const upload = (page: Page) => page.getByRole("button", { name: "Upload dataset" });
const wizard = (page: Page) => page.getByRole("dialog", { name: "Upload dataset" });
const dataset = (page: Page) => page.getByRole("combobox", { name: "Dataset" });
const signInButton = (page: Page) =>
  page.getByRole("complementary").getByRole("button", { name: "Sign in" });
const account = (page: Page) => page.getByRole("button", { name: /^Account/ });

async function datasets(page: Page): Promise<string[]> {
  await dataset(page).click();
  const names = await page.getByRole("option").allTextContents();
  await page.keyboard.press("Escape");
  return names;
}

async function expectRefused(page: Page, link: string): Promise<void> {
  await page.goto(link);
  await expect(page.getByRole("alert")).toContainText("unknown_profile · HTTP 404");
}

test("a workspace belongs to the person who uploaded it", async ({ page, browser }) => {
  const [owner, stranger] = [newAddress("owner"), newAddress("stranger")];
  const name = `E2E auth ${owner.slice(6, 30)}`;
  let id = "";
  try {
    const problems = watchConsole(page);
    await open(page, "/");
    await expect(signInButton(page)).toBeVisible();
    const builtIn = await datasets(page);
    expect(builtIn.length).toBeGreaterThan(0);

    // The first step, with an error in it.
    await upload(page).click();
    const window = signInWindow(page);
    await expect(window).toContainText("kept in a personal account");
    await expect(window.getByLabel("E-mail address")).toBeFocused();
    await expect(window.getByRole("link", { name: /^Continue with/ })).toHaveCount(0);
    await check(page);
    await window.getByRole("button", { name: "Sign in with a one-time code" }).click();
    await expect(window.getByLabel("E-mail address")).toBeFocused();
    await window.getByLabel("E-mail address").fill("nobody");
    await page.keyboard.press("Enter");
    await expect(window.getByRole("alert")).toHaveText("This is not an e-mail address.");
    await check(page);

    // The second one, with a wrong code first.
    await window.getByLabel("E-mail address").fill(owner);
    await page.keyboard.press("Enter");
    const code = window.getByLabel("6-digit code");
    await expect(code).toBeFocused();
    await expect(window.getByRole("button", { name: /^Send a new code in \d+ s$/ })).toBeVisible();
    await check(page);
    const right = await readCode(owner);
    await code.fill(right === "000000" ? "111111" : "000000");
    await page.keyboard.press("Enter");
    await expect(window.getByRole("alert")).toContainText("4 attempts are left");
    await expect(code).toBeFocused();
    await check(page);
    await code.fill(right);
    await page.keyboard.press("Enter");

    // Straight on to what was asked for.
    await expect(page.getByRole("heading", { name: "Choose a file" })).toBeFocused();
    const sample = await page.request.get("/api/v1/ingest/sample");
    await page
      .locator("input[type=file]")
      .setInputFiles({ name: "own.csv", mimeType: "text/csv", buffer: await sample.body() });
    await wizard(page).getByRole("textbox", { name: "Workspace name" }).fill(name);
    await wizard(page).getByRole("button", { name: "Build workspace" }).click();
    await wizard(page).getByRole("button", { name: "Open workspace" }).click({ timeout: BUILD_MS });
    await expect(page).toHaveURL(/profile=ws_[0-9a-f]{12}/);
    await expect(dataset(page)).toHaveText(name);
    id = new URL(page.url()).searchParams.get("profile") ?? "";
    const link = `/quality?profile=${id}`;
    await open(page, link);
    await expect(page.getByText("no row was lost")).toBeVisible();

    await account(page).click();
    await expect(page.getByRole("menu")).toContainText(owner);
    await check(page);
    await page.keyboard.press("Escape");
    await expect(account(page)).toBeFocused();

    // Signing out leads to the base data set, without a refusal on the way.
    await signOut(page);
    await expect(page).not.toHaveURL(/profile=/);
    await expect(page.getByText("no row was lost")).toBeVisible();
    await expect(page.getByRole("alert")).toHaveCount(0);
    await expect(signInButton(page)).toBeFocused();
    expect(await datasets(page)).toEqual(builtIn);
    // The browser reports one refusal: the wrong code.
    expect(problems.filter((p) => !p.includes("status of 422"))).toEqual([]);
    expect(problems.length).toBeLessThanOrEqual(1);

    // A guest with the link, also from the history.
    await page.goto(link);
    await expect(page.getByRole("alert", { name: "Sign in to open this data set" })).toBeVisible();
    await expect(page.getByText("unknown_profile")).toHaveCount(0);
    await expect(page.getByRole("main").getByRole("link", { name: /^Open / })).toBeVisible();
    await check(page);

    // Another person who signs in right there.
    await page.getByRole("main").getByRole("button", { name: "Sign in" }).click();
    await signInByWindow(page, stranger);
    await expect(account(page)).toBeFocused();
    await expect(page.getByRole("alert")).toContainText("unknown_profile · HTTP 404");
    await expect(page.getByRole("main").getByRole("button", { name: "Sign in" })).toHaveCount(0);
    await check(page);
    await page.getByRole("link", { name: /^Open / }).click();
    await expect(page.getByText("no row was lost")).toBeVisible();
    expect(await datasets(page)).toEqual(builtIn);
    await expectRefused(page, link);
    const { workspaces } = (await (await page.request.get("/api/v1/workspaces")).json()) as {
      workspaces: { id: string }[];
    };
    expect(workspaces.map((w) => w.id)).not.toContain(id);
    expect((await page.request.delete(`/api/v1/workspaces/${id}`)).status()).toBe(404);
  } finally {
    // The owner signs in once more, which needs a second code.
    if (id) await removeAsOwner(browser, owner, id);
  }
});

async function removeAsOwner(browser: Browser, address: string, id: string): Promise<void> {
  const { baseURL } = test.info().project.use;
  const context = await browser.newContext(baseURL ? { baseURL } : {});
  const { request } = context;
  await signInByApi(request, address, 2);
  const removed = await request.delete(`/api/v1/workspaces/${id}`);
  expect(removed.status()).toBe(204);
  await context.close();
}

/** What a server says whose `.env` has a mail service, Google and Facebook. */
async function setUpEverything(page: Page): Promise<void> {
  await page.route("**/api/v1/auth/providers", (route) =>
    route.fulfill({
      json: {
        providers: [
          { id: "google", label: "Google", kind: "oauth" },
          { id: "facebook", label: "Facebook", kind: "oauth" },
          { id: "email_otp", label: "Email", kind: "otp" },
        ],
        email_delivery: "email",
        resend_after_seconds: 60,
        code_length: 6,
        password_min_length: 10,
        password_max_length: 128,
      },
    }),
  );
}

test("a provider brings the person back to the page, its filters and the upload", async ({
  page,
}) => {
  const address = newAddress("provider");
  await setUpEverything(page);
  // First the person cancels, then it works.
  let cancelled = false;
  await page.route("**/api/v1/auth/oauth/*/start*", async (route) => {
    let next = new URL(route.request().url()).searchParams.get("next") ?? "/";
    if (cancelled) await signInByApi(page.request, address);
    else next += `${next.includes("?") ? "&" : "?"}auth_error=access_denied`;
    cancelled = true;
    await route.fulfill({ status: 302, headers: { Location: next } });
  });

  await open(page, "/quality?zero_mode=delta");
  await expect(signInButton(page)).toBeVisible();
  await upload(page).click();
  const window = signInWindow(page);
  await expect(window.getByRole("link", { name: "Continue with Facebook" })).toBeVisible();
  await check(page);
  await window.getByRole("link", { name: "Continue with Google" }).click();
  await expect(window.getByRole("alert")).toContainText("The sign-in was cancelled.");
  await expect(page).toHaveURL(/\/quality\?zero_mode=delta$/);
  await check(page);

  await window.getByRole("link", { name: "Continue with Google" }).click();
  await expect(wizard(page)).toBeVisible();
  await expect(window).toHaveCount(0);
  await expect(page).toHaveURL(/\/quality\?zero_mode=delta$/);
  await page.keyboard.press("Escape");
  await expect(account(page)).toHaveAccessibleName(new RegExp(`^Account: ?${address}$`));
});

test("an account with a password: register, sign out, sign in, reset", async ({
  page,
  browser,
}) => {
  const address = newAddress("password");
  const [first, second] = ["four words are enough", "and four other words"];
  const problems = watchConsole(page);
  const dialog = (name: string) => page.getByRole("dialog", { name });
  const field = (label: string) => page.getByRole("dialog").getByLabel(label, { exact: true });
  const press = (name: string) =>
    page.getByRole("dialog").getByRole("button", { name, exact: true }).click();

  // Register: a mistake first, then the form, then the code.
  await open(page, "/quality");
  await signInButton(page).click();
  await expect(field("E-mail address")).toBeFocused();
  await page.getByRole("tab", { name: "Create account" }).click();
  await expect(dialog("Create account")).toBeVisible();
  await check(page);
  await field("Name (optional)").fill("Ann Example");
  await field("E-mail address").fill(address);
  await field("Password").fill("too short");
  await field("Confirm password").fill("something else");
  await press("Create account");
  await expect(field("Password")).toBeFocused();
  await expect(page.getByRole("alert")).toHaveCount(2);
  await check(page);
  await field("Password").fill(first);
  await press("Show password");
  await expect(field("Password")).toHaveAttribute("type", "text");
  await press("Hide password");
  await field("Confirm password").fill(first);
  await page.keyboard.press("Enter");
  await expect(field("6-digit code")).toBeFocused();
  await check(page);
  const code = await readCode(address);

  // Until the address is confirmed, the password opens nothing.
  await page.keyboard.press("Escape");
  await signInButton(page).click();
  await field("E-mail address").fill(address);
  await field("Password").fill(first);
  await press("Sign in");
  await expect(page.getByRole("alert")).toContainText("not confirmed yet");
  await check(page);
  await press("Send a code to confirm the address");
  await expect(page.getByRole("alert")).toContainText(/You can ask again in \d+ s\./);
  await press("I already have a code");
  await field("6-digit code").fill(code);
  await press("Confirm and sign in");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(account(page)).toHaveAccessibleName(new RegExp(`^Account: ?${address}$`));

  // Sign out, and in again with the password; a wrong one first.
  await signOut(page);
  await signInButton(page).click();
  await field("E-mail address").fill(address);
  await field("Password").fill(second);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alert")).toHaveText("The e-mail address or the password is wrong.");
  await expect(field("Password")).toBeFocused();
  await check(page);
  await field("Password").fill(first);
  await page.keyboard.press("Enter");
  await expect(account(page)).toBeFocused();

  // A second device, whose session has to end with the old password.
  const { baseURL } = test.info().project.use;
  const phone = await browser.newContext(baseURL ? { baseURL } : {});
  const data = { email: address, password: first };
  expect((await phone.request.post("/api/v1/auth/login", { data })).status()).toBe(200);
  const phoneUser = async () =>
    (await (await phone.request.get("/api/v1/auth/me")).json()) as unknown;
  expect(await phoneUser()).toMatchObject({
    user: { email: address, display_name: "Ann Example" },
  });

  // A new password with a code.
  await signOut(page);
  await signInButton(page).click();
  await field("E-mail address").fill(address);
  await press("Forgot password?");
  await expect(dialog("Reset password")).toBeVisible();
  await expect(field("E-mail address")).toHaveValue(address);
  await check(page);
  await press("Send code");
  await field("6-digit code").fill(await readCode(address, 2));
  await field("New password").fill(second);
  await check(page);
  await press("Set password and sign in");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(account(page)).toBeFocused();
  expect(await phoneUser()).toEqual({ user: null });
  expect((await phone.request.post("/api/v1/auth/login", { data })).status()).toBe(401);
  await phone.close();

  await signOut(page);
  await signInButton(page).click();
  await field("E-mail address").fill(address);
  await field("Password").fill(second);
  await press("Sign in");
  await expect(account(page)).toHaveAccessibleName(new RegExp(`^Account: ?${address}$`));
  // The browser reports the three refusals that were asked for: 403, 429 and 401.
  expect(problems.filter((p) => !/status of (403|429|401)/u.test(p))).toEqual([]);
});

test("the sign-in window fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 667 });
  await open(page, "/quality");
  await signInButton(page).click();
  const window = page.getByRole("dialog");
  for (const name of ["Create account", "Sign in"]) {
    await window.getByRole("tab", { name }).click();
    await window.getByRole("button", { name, exact: true }).scrollIntoViewIfNeeded();
    await expect(window.getByRole("button", { name, exact: true })).toBeInViewport();
    expect(await window.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
    await check(page);
  }
});

test("Google and Facebook are on both tabs of a phone, and a lost mail is said", async ({
  page,
}) => {
  await setUpEverything(page);
  const lost = "The code could not be sent: the mail service of this server refused the message.";
  await page.route("**/api/v1/auth/register", (route) =>
    route.fulfill({
      status: 502,
      json: { code: "email_not_sent", message: lost, trace_id: "t", details: null },
    }),
  );
  await page.setViewportSize({ width: 375, height: 667 });
  await open(page, "/quality");
  await signInButton(page).click();
  const window = page.getByRole("dialog");
  for (const name of ["Sign in", "Create account"]) {
    await window.getByRole("tab", { name }).click();
    for (const provider of ["Google", "Facebook"]) {
      const link = window.getByRole("link", { name: `Continue with ${provider}` });
      await expect(link).toBeVisible();
      await expect(link).toHaveAttribute(
        "href",
        `/api/v1/auth/oauth/${provider.toLowerCase()}/start?next=%2Fquality`,
      );
    }
    expect(await window.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
    await check(page);
  }
  await window.getByLabel("E-mail address").fill(newAddress("lost"));
  await window.getByLabel("Password", { exact: true }).fill("four words are enough");
  await window.getByLabel("Confirm password").fill("four words are enough");
  await window.getByRole("button", { name: "Create account", exact: true }).click();
  await expect(window.getByRole("alert")).toHaveText(lost);
  await check(page);
});

test("a session that ended in another tab does not lose the wizard", async ({ page, context }) => {
  const address = newAddress("tabs");
  const name = `E2E ${address.slice(0, 30)}`;
  await open(page, "/");
  await signInButton(page).click();
  await signInByWindow(page, address);
  await expect(account(page)).toBeFocused();
  // The code for later, as soon as the server gives another one.
  await requestCode(page.request, address);
  const later = await readCode(address, 2);

  await upload(page).click();
  const sample = await page.request.get("/api/v1/ingest/sample");
  await page
    .locator("input[type=file]")
    .setInputFiles({ name: "own.csv", mimeType: "text/csv", buffer: await sample.body() });
  const field = wizard(page).getByRole("textbox", { name: "Workspace name" });
  await field.fill(name);

  const other = await context.newPage();
  await open(other, "/");
  await signOut(other);
  await other.close();

  const build = wizard(page).getByRole("button", { name: "Build workspace" });
  await build.click();
  const window = signInWindow(page);
  await expect(window).toContainText("Your session has ended.");
  await expect(wizard(page)).toHaveCount(0);
  await window.getByRole("button", { name: "Sign in with a one-time code" }).click();
  await window.getByLabel("E-mail address").fill(address);
  await page.keyboard.press("Enter");
  await expect(window.getByRole("alert")).toContainText(/You can ask again in \d+ s\./);
  await check(page);
  await window.getByRole("button", { name: "I already have a code" }).click();
  await window.getByLabel("6-digit code").fill(later);
  await page.keyboard.press("Enter");

  // The file is still there on the server as well.
  await expect(field).toHaveValue(name);
  await build.click();
  await expect(wizard(page).getByRole("button", { name: "Open workspace" })).toBeVisible({
    timeout: BUILD_MS,
  });
  await wizard(page).getByRole("button", { name: "Delete workspace" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete workspace" }).click();
  await expect(page.getByText(`“${name}” was deleted.`)).toBeVisible();
});
