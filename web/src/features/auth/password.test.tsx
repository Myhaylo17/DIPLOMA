/** Accounts with a password: the two tabs, a registration with its code, and a new password. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import type { AuthProviders } from "@/api/types";
import { authProviders } from "@/test/api";
import { button, ingestServer, refuse } from "@/test/ingest";
import { renderApp } from "@/test/render";

type Options = NonNullable<Parameters<typeof ingestServer>[0]>;
type Server = ReturnType<typeof ingestServer>;

const MAIL = "ann@example.com";
const SECRET = "four words are enough";
const withProviders: AuthProviders = {
  ...authProviders,
  email_delivery: "email",
  providers: [
    { id: "google", label: "Google", kind: "oauth" },
    { id: "facebook", label: "Facebook", kind: "oauth" },
    ...authProviders.providers,
  ],
};
const providers = { "/auth/providers": () => withProviders };

const windowOf = (name: string) => screen.findByRole("dialog", { name });
const tab = (name: string) => screen.findByRole("tab", { name });
const email = () => screen.findByRole("textbox", { name: "E-mail address" });
const password = (label = "Password") => screen.findByLabelText<HTMLInputElement>(label);
const code = () => screen.findByRole("textbox", { name: "6-digit code" });
const account = () => screen.findByRole("button", { name: /^Account/ });
const bodies = (server: Pick<Server, "to">, route: string) =>
  server.to(route).map((call) => JSON.parse(call.init?.body as string) as unknown);

async function guest(overrides: Options["overrides"] = {}) {
  const server = ingestServer({ user: null, overrides: { ...providers, ...overrides } });
  const user = userEvent.setup();
  const view = renderApp("/quality");
  await user.click(await button("Sign in"));
  await windowOf("Sign in");
  return { ...server, ...view, user };
}
async function registering(overrides?: Options["overrides"]) {
  const view = await guest(overrides);
  await view.user.click(await tab("Create account"));
  await windowOf("Create account");
  return view;
}
async function fill(user: UserEvent, secret = SECRET, again = secret) {
  await user.type(await email(), MAIL);
  await user.type(await password(), secret);
  await user.type(await password("Confirm password"), again);
}

describe("the two tabs", () => {
  it("offers the providers on both and keeps the address", async () => {
    const { user } = await guest();
    expect(await email()).toHaveFocus();
    expect(await tab("Sign in")).toHaveAttribute("aria-selected", "true");
    await user.type(await email(), MAIL);
    for (const name of ["Create account", "Sign in"]) {
      await user.click(await tab(name));
      expect(await windowOf(name)).toBeVisible();
      expect(await tab(name)).toHaveFocus();
      expect(await email()).toHaveValue(MAIL);
      expect(screen.getByRole("link", { name: "Continue with Google" })).toBeVisible();
      expect(screen.getByRole("link", { name: "Continue with Facebook" })).toBeVisible();
    }
  });

  it("changes with the arrow keys", async () => {
    const { user } = await guest();
    await user.click(await tab("Sign in"));
    await user.keyboard("{ArrowRight}");
    expect(await windowOf("Create account")).toBeVisible();
    expect(await tab("Create account")).toHaveFocus();
  });
});

describe("signing in with a password", () => {
  it("checks here that both fields are filled", async () => {
    const { user, to } = await guest();
    await user.click(await button("Sign in"));
    expect(await email()).toHaveAccessibleDescription("Enter your e-mail address.");
    expect(await password()).toHaveAccessibleDescription("Enter your password.");
    expect(await email()).toHaveFocus();
    await user.type(await email(), `${MAIL}{Enter}`);
    expect(await email()).toBeValid();
    expect(await password()).toHaveFocus();
    expect(to("/auth/login")).toHaveLength(0);
  });

  it("signs in, and keeps the password nowhere", async () => {
    const view = await guest();
    const { user, client } = view;
    expect(await email()).toHaveAttribute("autocomplete", "username");
    expect(await password()).toHaveAttribute("autocomplete", "current-password");
    await user.type(await email(), MAIL);
    await user.type(await password(), `${SECRET}{Enter}`);
    await waitFor(async () => {
      expect(await account()).toHaveFocus();
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(bodies(view, "/auth/login")).toEqual([{ email: MAIL, password: SECRET }]);
    await waitFor(() => {
      expect(client.getMutationCache().getAll()).toHaveLength(0);
    });
  });

  it("shows and hides the password", async () => {
    const { user } = await guest();
    await user.type(await password(), SECRET);
    expect(await password()).toHaveAttribute("type", "password");
    await user.click(await button("Show password"));
    expect(await password()).toHaveAttribute("type", "text");
    expect(await password()).toHaveValue(SECRET);
    await user.click(await button("Hide password"));
    expect(await password()).toHaveAttribute("type", "password");
  });

  it("says that something is wrong, but not what", async () => {
    const { user } = await guest({
      "/auth/login": () => refuse(401, "invalid_credentials", "The address or password is wrong."),
    });
    await user.type(await email(), MAIL);
    await user.type(await password(), `${SECRET}{Enter}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("The address or password is wrong.");
    expect(await password()).toHaveFocus();
    expect(await email()).toBeValid();
    await user.keyboard("x");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says how long to wait after too many attempts", async () => {
    const { user } = await guest({
      "/auth/login": () =>
        refuse(429, "login_rate_limited", "Too many attempts.", { retry_after_seconds: 900 }),
    });
    await user.type(await email(), MAIL);
    await user.type(await password(), `${SECRET}{Enter}`);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many attempts. You can try again in 15 min.",
    );
    expect(screen.queryByRole("button", { name: "I already have a code" })).toBeNull();
  });

  it("offers a code when the address was never confirmed", async () => {
    const view = await guest({
      "/auth/login": () => refuse(403, "email_not_verified", "This address is not confirmed yet."),
    });
    const { user } = view;
    await user.type(await email(), MAIL);
    await user.type(await password(), `${SECRET}{Enter}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("not confirmed yet");
    await user.click(await button("Send a code to confirm the address"));
    await user.type(await code(), "123456{Enter}");
    expect(await account()).toBeVisible();
    expect(bodies(view, "/auth/register")).toEqual([{ email: MAIL, password: SECRET }]);
    expect(bodies(view, "/auth/register/verify")).toEqual([{ email: MAIL, code: "123456" }]);
  });
});

describe("a new account", () => {
  it("says how long a password has to be and checks both fields", async () => {
    const { user, to } = await registering();
    expect(await password()).toHaveAccessibleDescription(/^At least 10 characters/);
    await user.click(await button("Create account"));
    expect(await email()).toHaveFocus();
    expect(await password()).toHaveAccessibleDescription(/Enter a password\./);
    // Nine letters, each of two code points, and nine signs of two code units.
    for (const short of ["123456789", "é".repeat(9), "🚗".repeat(9)]) {
      await user.clear(await password());
      await user.type(await password(), short);
      await user.click(await button("Create account"));
      expect(await password()).toHaveAccessibleDescription(/needs at least 10 characters/);
    }
    await user.clear(await password());
    await user.click(await password());
    await user.paste("x".repeat(129));
    await user.click(await button("Create account"));
    expect(await password()).toHaveAccessibleDescription(/at most 128 characters/);

    await user.clear(await email());
    await user.clear(await password());
    await fill(user, SECRET, "something else");
    await user.keyboard("{Enter}");
    expect(await password("Confirm password")).toHaveAccessibleDescription(
      "The two passwords are not the same.",
    );
    expect(await password("Confirm password")).toHaveFocus();
    expect(to("/auth/register")).toHaveLength(0);
  });

  it("goes from the form over the code into the account", async () => {
    const view = await registering();
    const { user } = view;
    await user.type(await screen.findByLabelText("Name (optional)"), " Ann ");
    await fill(user);
    expect(await password()).toHaveAttribute("autocomplete", "new-password");
    await user.keyboard("{Enter}");
    expect(await code()).toHaveFocus();
    expect(await windowOf("Create account")).toHaveTextContent(
      `We have sent a code to ${MAIL}. It works for 10 minutes.`,
    );
    expect(screen.queryByRole("tab")).toBeNull();
    expect(
      await screen.findByRole("button", { name: /^Send a new code in \d+ s$/ }),
    ).toHaveAttribute("aria-disabled", "true");
    await user.type(await code(), "123456{Enter}");
    await waitFor(async () => {
      expect(await account()).toHaveFocus();
    });
    expect(bodies(view, "/auth/register")).toEqual([
      { email: MAIL, password: SECRET, display_name: "Ann" },
    ]);
    expect(bodies(view, "/auth/register/verify")).toEqual([{ email: MAIL, code: "123456" }]);
  });

  it("shows what the server says at the field it is about", async () => {
    let answer = () => refuse(422, "weak_password", "This password is too easy to guess.");
    const { user } = await registering({ "/auth/register": () => answer() });
    await fill(user);
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("too easy to guess");
    expect(await password()).toBeInvalid();
    expect(await password()).toHaveFocus();
    expect(await email()).toBeValid();

    answer = () => refuse(429, "otp_rate_limited", "Too many codes.", { retry_after_seconds: 50 });
    await user.click(await button("Create account"));
    await waitFor(async () => {
      expect(await email()).toHaveAccessibleDescription(
        "Too many codes. You can ask again in 50 s.",
      );
    });
    // The window was closed after the first code: it still works.
    await user.click(await button("I already have a code"));
    await user.type(await code(), "123456{Enter}");
    expect(await account()).toBeVisible();
  });

  it("says that the mail did not leave, and tries again", async () => {
    const lost = "The code could not be sent: the mail service of this server refused the message.";
    let works = false;
    const { user } = await registering({
      "/auth/register": () =>
        works
          ? { email: MAIL, expires_in_seconds: 600, resend_after_seconds: 60 }
          : refuse(502, "email_not_sent", lost),
    });
    await fill(user);
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(lost);
    expect(await email()).toHaveAccessibleDescription(lost);
    expect(await password()).toHaveValue(SECRET);
    works = true;
    await user.click(await button("Create account"));
    expect(await code()).toHaveFocus();
  });

  it("goes back to the form with the address, but without the password", async () => {
    const { user } = await registering();
    await fill(user);
    await user.keyboard("{Enter}");
    await code();
    await user.click(await button("Use another address"));
    expect(await windowOf("Create account")).toBeVisible();
    expect(await email()).toHaveValue(MAIL);
    expect(await password()).toHaveValue("");
  });
});

describe("a forgotten password", () => {
  async function asked(overrides?: Options["overrides"]) {
    const view = await guest(overrides);
    await view.user.type(await email(), MAIL);
    await view.user.click(await button("Forgot password?"));
    expect(await windowOf("Reset password")).toBeVisible();
    expect(await email()).toHaveValue(MAIL);
    expect(await email()).toHaveFocus();
    await view.user.keyboard("{Enter}");
    await code();
    return view;
  }

  it("sets a new one with the code and signs in", async () => {
    const view = await asked();
    const { user } = view;
    // It does not claim that there is an account.
    expect(await code()).toHaveAccessibleDescription(
      `If there is an account for ${MAIL}, we have sent it a code. It works for 10 minutes.`,
    );
    await user.type(await code(), "123456{Enter}");
    expect(await password("New password")).toHaveFocus();
    expect(await password("New password")).toHaveAccessibleDescription(/Enter a password\./);
    expect(view.to("/auth/password/reset")).toHaveLength(0);
    await user.type(await password("New password"), `${SECRET}{Enter}`);
    expect(await account()).toBeVisible();
    expect(bodies(view, "/auth/password/forgot")).toEqual([{ email: MAIL }]);
    expect(bodies(view, "/auth/password/reset")).toEqual([
      { email: MAIL, code: "123456", new_password: SECRET },
    ]);
  });

  it("tells a wrong code from a weak password", async () => {
    let answer = () => refuse(422, "weak_password", "This password is too easy to guess.");
    const { user } = await asked({ "/auth/password/reset": () => answer() });
    await user.type(await code(), "123456");
    await user.type(await password("New password"), `${SECRET}{Enter}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("too easy to guess");
    expect(await password("New password")).toBeInvalid();
    expect(await code()).toBeValid();
    answer = () => refuse(422, "invalid_code", "This code is wrong.", { attempts_left: 1 });
    await user.keyboard("{Enter}");
    await waitFor(async () => {
      expect(await code()).toHaveAccessibleDescription(/wrong\. 1 attempt is left\./);
    });
    expect(await code()).toHaveFocus();
    expect(await password("New password")).toHaveValue(SECRET);
  });

  it("goes back to the sign-in", async () => {
    const { user } = await guest();
    await user.click(await button("Forgot password?"));
    await user.type(await email(), MAIL);
    await user.click(await button("Back to sign in"));
    const window = within(await windowOf("Sign in"));
    expect(window.getByRole("tab", { name: "Sign in" })).toBeVisible();
    expect(await email()).toHaveValue(MAIL);
    expect(await email()).toHaveFocus();
  });
});
