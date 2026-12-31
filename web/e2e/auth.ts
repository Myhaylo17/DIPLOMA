/**
 * Signing in as a test does it: the API runs with the console sender, which appends every code to a
 * file (`EMAIL_OUTBOX_FILE`). No route returns a code. One address gets one code of a kind in 30
 * seconds (60 on a server that `playwright.config.ts` did not start) and five in an hour, so every
 * test has an address of its own and signs in with it once if it can.
 */
import { readFileSync } from "node:fs";
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

/** An address that nobody has used before. */
export function newAddress(name = "e2e"): string {
  const { workerIndex, repeatEachIndex } = test.info();
  const unique = `${Date.now()}-${workerIndex}-${repeatEachIndex}-${Math.random().toString(36).slice(2, 8)}`;
  return `${name}-${unique}@example.com`;
}

function codesOf(address: string): string[] {
  let text = "";
  try {
    text = readFileSync(process.env["E2E_OUTBOX"] ?? "", "utf8");
  } catch {
    // The file appears with the first code.
  }
  return text
    .split("\n")
    .slice(0, -1) // what follows the last line break is not complete yet
    .map((line) => JSON.parse(line) as { to: string; code: string })
    .filter((mail) => mail.to === address)
    .map((mail) => mail.code);
}

/** The newest code for the address; waits until there are `count` of them. */
export async function readCode(address: string, count = 1): Promise<string> {
  await expect
    .poll(() => codesOf(address).length, { message: `no code for ${address} in the outbox` })
    .toBeGreaterThanOrEqual(count);
  return codesOf(address).at(-1) ?? "";
}

/**
 * Asks for a code, and again while the server says to wait: one address gets one code in a minute,
 * and two requests of the same moment count as too fast.
 */
export async function requestCode(request: APIRequestContext, address: string): Promise<void> {
  await expect(async () => {
    const answer = await request.post("/api/v1/auth/otp/request", { data: { email: address } });
    expect(answer.status(), await answer.text()).toBe(202);
  }).toPass({ timeout: 70_000, intervals: [1_000, 2_000] });
}

/** Signs in without the window. With `page.request` the page has the session from then on. */
export async function signInByApi(
  request: APIRequestContext,
  address: string,
  /** Which code of this address it is. */
  count = 1,
): Promise<void> {
  await requestCode(request, address);
  const data = { email: address, code: await readCode(address, count) };
  const answer = await request.post("/api/v1/auth/otp/verify", { data });
  expect(answer.status(), await answer.text()).toBe(200);
}

export const signInWindow = (page: Page) => page.getByRole("dialog", { name: "Sign in" });

/** Goes through both steps of a sign-in with a code in the window that is open. */
export async function signInByWindow(page: Page, address: string): Promise<void> {
  const window = signInWindow(page);
  await window.getByRole("button", { name: "Sign in with a one-time code" }).click();
  await window.getByLabel("E-mail address").fill(address);
  await window.getByRole("button", { name: "Send code" }).click();
  await window.getByLabel("6-digit code").fill(await readCode(address));
  await window.getByRole("button", { name: "Sign in" }).click();
  await expect(window).toHaveCount(0);
}

export async function signOut(page: Page): Promise<void> {
  await page.getByRole("button", { name: /^Account/ }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" }).first()).toBeVisible();
}
