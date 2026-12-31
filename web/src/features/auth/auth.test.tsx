/** The sign-in: the window, the account in the sidebar, and what is forgotten between two people. */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import type { AuthProviders, OtpVerify } from "@/api/types";
import { authProviders, fixtures, workspaces } from "@/test/api";
import {
  ann,
  button,
  give,
  ingestServer,
  jobAt,
  mapped,
  person,
  refuse,
  uploaded,
  WORKSPACE_ID,
} from "@/test/ingest";
import { renderApp } from "@/test/render";

type Options = Parameters<typeof ingestServer>[0];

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
const HERE = `/quality?profile=${WORKSPACE_ID}`;
const MAIL = "ann@example.com";

const signInWindow = () => screen.findByRole("dialog", { name: "Sign in" });
const account = () => screen.findByRole("button", { name: /^Account/ });
const email = () => screen.findByRole("textbox", { name: "E-mail address" });
const code = () => screen.findByRole("textbox", { name: "6-digit code" });

/** As a guest, with the window open. */
async function guest(options: Options = {}, url = "/quality") {
  const server = ingestServer({ user: null, ...options });
  const user = userEvent.setup();
  const view = renderApp(url);
  await user.click(await button("Sign in"));
  await signInWindow();
  return { ...server, ...view, user };
}
/** As a guest who has chosen to sign in with a code. */
async function byCode(options?: Options, url?: string) {
  const view = await guest(options, url);
  await view.user.click(await button("Sign in with a one-time code"));
  return view;
}
/** As a guest, with the field for the code open. */
async function withCode(options?: Options, url?: string) {
  const view = await byCode(options, url);
  await view.user.type(await email(), `${MAIL}{Enter}`);
  await code();
  return view;
}
async function signInAs(user: UserEvent, address: string) {
  await user.type(await email(), address);
  await user.type(await screen.findByLabelText("Password"), "four words are enough{Enter}");
}
async function signOut(user: UserEvent) {
  await user.click(await account());
  await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));
  expect(await button("Sign in")).toBeVisible();
}
/** The tab comes back to the front. */
const comeBack = () => {
  fireEvent(document, new Event("visibilitychange"));
  fireEvent(window, new Event("visibilitychange"));
};
const datasets = async (user: UserEvent) => {
  await user.click(await screen.findByRole("combobox", { name: "Dataset" }));
  const names = (await screen.findAllByRole("option")).map((o) => o.textContent);
  await user.keyboard("{Escape}");
  return names;
};

describe("the account in the sidebar", () => {
  it("offers a guest to sign in and shows the page without waiting for the answer", async () => {
    ingestServer({ overrides: { "/auth/me": () => new Promise(() => undefined) } });
    const { unmount } = renderApp("/quality");
    expect(await screen.findByRole("region", { name: "Data Health" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Sign in" })).toBeNull();
    unmount();
    ingestServer({ user: null });
    renderApp("/quality");
    expect(await button("Sign in")).toBeVisible();
    expect(screen.queryByRole("button", { name: /^Account/ })).toBeNull();
  });

  it("treats a failed answer as a guest", async () => {
    ingestServer({ overrides: { "/auth/me": () => refuse(500, "internal_error", "Boom.") } });
    renderApp("/quality");
    expect(await button("Sign in")).toBeVisible();
    expect(screen.queryByText("Boom.")).toBeNull();
  });

  it("shows a user the address, the name and Sign out", async () => {
    ingestServer({ user: person("ann", { display_name: "Ann Example" }) });
    const user = userEvent.setup();
    renderApp();
    expect(await account()).toHaveAccessibleName(/^Account: ?ann@example\.com$/);
    expect(screen.queryByRole("button", { name: "Sign in" })).toBeNull();
    await user.click(await account());
    const menu = await screen.findByRole("menu");
    expect(menu).toHaveTextContent(`Signed in asAnn Example${MAIL}`);
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeVisible();
  });

  it("asks for the picture without a referrer and falls back to a letter", async () => {
    ingestServer({ user: person("ann", { avatar_url: "https://pictures.example/ann.png" }) });
    renderApp();
    const button = await account();
    const image = button.querySelector("img");
    expect(image).toHaveAttribute("referrerpolicy", "no-referrer");
    if (image) fireEvent.error(image);
    expect(button.querySelector("img")).toBeNull();
    expect(button).toHaveTextContent(`aAccount: ${MAIL}`);
  });

  it("says so when signing out did not work", async () => {
    ingestServer({
      overrides: { "/auth/logout": () => refuse(500, "internal_error", "Boom.") },
    });
    const user = userEvent.setup();
    renderApp();
    await user.click(await account());
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You are still signed in. Boom.");
    expect(await account()).toBeVisible();
  });
});

describe("the ways to sign in", () => {
  it("hides a provider that is not set up", async () => {
    await guest();
    expect(await email()).toHaveFocus();
    expect(screen.queryByRole("link", { name: /^Continue with/ })).toBeNull();
    expect(screen.queryByText("or")).toBeNull();
  });

  it("leads to the providers and back to this page with its filters", async () => {
    const { router } = await guest({ overrides: providers }, "/quality?metric_id=profit");
    for (const [label, id] of [
      ["Google", "google"],
      ["Facebook", "facebook"],
    ]) {
      const link = await screen.findByRole("link", { name: `Continue with ${label ?? ""}` });
      const url = new URL((link as HTMLAnchorElement).href);
      expect(url.pathname).toBe(`/api/v1/auth/oauth/${id ?? ""}/start`);
      expect(url.searchParams.get("next")).toBe("/quality?metric_id=profit");
    }
    expect(screen.getByText("or")).toBeVisible();
    // An address the server would not take loses the filters, not the page or the data set.
    const long = "x".repeat(2100);
    await act(() => router.navigate(`${HERE}&filters=${long}`));
    const link = await screen.findByRole("link", { name: "Continue with Google" });
    expect(new URL((link as HTMLAnchorElement).href).searchParams.get("next")).toBe(HERE);
  });

  it("keeps the address and the password when the list does not load", async () => {
    await guest({
      overrides: { "/auth/providers": () => refuse(500, "internal_error", "Boom.") },
    });
    expect(await email()).toHaveFocus();
  });

  it("gives the focus back to its opener", async () => {
    const { user } = await guest();
    await email();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(async () => {
      expect(await button("Sign in")).toHaveFocus();
    });
  });
});

describe("the code by e-mail", () => {
  it("checks the address here and shows what the server says about it", async () => {
    const { user, to } = await byCode({
      overrides: {
        "/auth/otp/request": () => refuse(422, "invalid_email", "This is not an e-mail address."),
      },
    });
    const field = await email();
    await user.keyboard("{Enter}");
    expect(field).toBeInvalid();
    expect(field).toHaveAccessibleDescription(/\. Enter your e-mail address\.$/);
    await user.type(field, "ann{Enter}");
    expect(field).toHaveAccessibleDescription(/\. This is not an e-mail address\.$/);
    expect(to("/auth/otp/request")).toHaveLength(0);
    await user.type(field, "ann@{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("This is not an e-mail address.");
    expect(field).toHaveFocus();
    expect(to("/auth/otp/request")).toHaveLength(1);
    await user.type(field, "x");
    expect(field).toBeValid();
  });

  it("signs in with the code, also a pasted one with a space", async () => {
    const { user, to } = await withCode();
    const field = await code();
    expect(field).toHaveFocus();
    expect(field).toHaveAttribute("autocomplete", "one-time-code");
    expect(field).toHaveAttribute("inputmode", "numeric");
    expect(field).toHaveAccessibleDescription(/ann@example\.com is in the log of the server/);
    expect(field).toHaveAccessibleDescription(/works for 10 minutes/);
    await user.keyboard("12{Enter}");
    expect(field).toHaveAccessibleDescription(/Enter the 6 digits of the code\./);
    expect(to("/auth/otp/verify")).toHaveLength(0);
    await user.clear(field);
    await user.paste("123 456");
    expect(field).toHaveValue("123456");
    await user.keyboard("{Enter}");
    await waitFor(async () => {
      expect(await account()).toHaveFocus();
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    const body = JSON.parse(to("/auth/otp/verify")[0]?.init?.body as string) as OtpVerify;
    expect(body).toEqual({ email: MAIL, code: "123456" });
  });

  it("says that the code was sent when there is a mail service", async () => {
    await withCode({ overrides: providers });
    expect(await code()).toHaveAccessibleDescription(
      "We have sent a code to ann@example.com. It works for 10 minutes.",
    );
  });

  it("counts the attempts that are left and keeps the code to correct it", async () => {
    let left = 2;
    const { user } = await withCode({
      overrides: {
        "/auth/otp/verify": () =>
          left > 0
            ? refuse(422, "invalid_code", "This code is wrong.", { attempts_left: left-- })
            : refuse(422, "code_expired", "This code cannot be used any more."),
      },
    });
    const field = await code();
    await user.type(field, "111111{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This code is wrong. 2 attempts are left.",
    );
    expect(field).toBeInvalid();
    expect(field).toHaveFocus();
    // The wrong code is selected: typing replaces it.
    await user.keyboard("222222");
    expect(field).toHaveValue("222222");
    expect(screen.queryByRole("alert")).toBeNull();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("1 attempt is left.");
    await user.keyboard("{Enter}");
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("This code cannot be used any more.");
    });
    expect(field).toHaveAccessibleDescription(/cannot be used any more/);
  });

  it("says how long to wait and still takes a code that was sent before", async () => {
    const { user } = await byCode({
      overrides: {
        "/auth/otp/request": () =>
          refuse(429, "otp_rate_limited", "Too many codes were asked for.", {
            retry_after_seconds: 600,
          }),
      },
    });
    await user.type(await email(), `${MAIL}{Enter}`);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many codes were asked for. You can ask again in 10 min.",
    );
    await user.click(await button("I already have a code"));
    expect(await code()).toHaveFocus();
    expect(await button("Send a new code in 10 min")).toHaveAttribute("aria-disabled", "true");
    await user.type(await code(), "123456{Enter}");
    expect(await account()).toBeVisible();
  });

  it("goes back to the address and keeps it", async () => {
    const { user } = await withCode();
    await user.click(await button("Use another address"));
    expect(await email()).toHaveValue(MAIL);
    expect(await email()).toHaveFocus();
  });
});

describe("another code", () => {
  beforeEach(() => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"],
    });
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  const pass = async (seconds: number) => {
    for (let i = 0; i < seconds; i++) await act(() => vi.advanceTimersByTimeAsync(1000));
  };

  it("can be asked for when the time of the server is over", async () => {
    let asked = 0;
    const { user, to } = await withCode({
      overrides: {
        "/auth/otp/request": () => {
          asked += 1;
          return asked === 2
            ? refuse(429, "otp_rate_limited", "Too many codes.", { retry_after_seconds: 30 })
            : { email: MAIL, expires_in_seconds: 600, resend_after_seconds: 20 };
        },
      },
    });
    const again = await screen.findByRole("button", { name: /^Send a new code in \d+ s$/ });
    const seconds = () => Number(/\d+/.exec(again.textContent)?.[0] ?? 0);
    expect(seconds()).toBeGreaterThan(15);
    expect(seconds()).toBeLessThanOrEqual(20);
    // Seen, but not announced every second.
    expect(again.closest("[aria-live],[role=status],[role=alert]")).toBeNull();
    const before = seconds();
    await pass(5);
    expect(seconds()).toBeLessThan(before);
    await user.click(again);
    expect(to("/auth/otp/request")).toHaveLength(1);

    await pass(20);
    expect(again).toHaveTextContent(/^Send a new code$/);
    await user.click(again);
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many codes.");
    expect(seconds()).toBeGreaterThan(20);
    await pass(31);
    await user.type(await code(), "111");
    await user.click(await button("Send a new code"));
    expect(await screen.findByText(/^A new code was sent\./)).toBeInTheDocument();
    expect(await code()).toHaveFocus();
    expect(await code()).toHaveValue("");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("back from a provider", () => {
  it.each([
    ["access_denied", "The sign-in was cancelled."],
    ["sign_in_expired", "The sign-in took too long"],
    ["provider_error", "The provider did not confirm the sign-in."],
    ["something_new", "The sign-in did not work."],
    ["__proto__", "The sign-in did not work."],
  ])("explains %s once and cleans the address", async (reason, text) => {
    ingestServer({ user: null });
    const user = userEvent.setup();
    const { router } = renderApp(`/quality?metric_id=profit&auth_error=${reason}`);
    const opened = within(await signInWindow());
    expect(await opened.findByRole("alert")).toHaveTextContent(text);
    expect(router.state.location.search).toBe("?metric_id=profit");
    expect(router.state.historyAction).toBe("REPLACE");
    await user.keyboard("{Escape}");
    await user.click(await button("Sign in"));
    await email();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not come back after signing in and out", async () => {
    ingestServer({ user: null });
    const user = userEvent.setup();
    renderApp("/quality?auth_error=access_denied");
    await signInAs(user, MAIL);
    await signOut(user);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("opens the wizard that was asked for before", async () => {
    ingestServer();
    const { router } = renderApp("/quality?metric_id=profit&after=upload");
    expect(await screen.findByRole("dialog", { name: "Upload dataset" })).toBeVisible();
    expect(router.state.location.search).toBe("?metric_id=profit");
  });

  it("still leads to the wizard when the provider did not work", async () => {
    ingestServer({ user: null, overrides: providers });
    const user = userEvent.setup();
    const { router } = renderApp("/quality?after=upload&auth_error=provider_error");
    const opened = within(await signInWindow());
    expect(await opened.findByRole("alert")).toHaveTextContent("The provider did not confirm");
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(router.state.location.search).toBe("");
    const link = await screen.findByRole("link", { name: "Continue with Google" });
    expect(new URL((link as HTMLAnchorElement).href).searchParams.get("next")).toBe(
      "/quality?after=upload",
    );
    await signInAs(user, MAIL);
    expect(await screen.findByRole("dialog", { name: "Upload dataset" })).toBeVisible();
  });
});

describe("an upload needs an account", () => {
  it("asks a guest to sign in, says why, and opens the wizard after it", async () => {
    const { to } = ingestServer({ user: null });
    const user = userEvent.setup();
    renderApp("/quality");
    await button("Sign in");
    await user.click(await button("Upload dataset"));
    expect(await signInWindow()).toHaveAccessibleDescription(
      /kept in a personal account, and only you can see them/,
    );
    await signInAs(user, MAIL);
    expect(await screen.findByRole("dialog", { name: "Upload dataset" })).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toHaveFocus();
    await give(user);
    expect(await screen.findByRole("heading", { name: "Map the columns" })).toBeVisible();
    expect(to("/ingest/upload")).toHaveLength(1);
  });

  it("forgets the wish when the guest closes the window", async () => {
    ingestServer({ user: null });
    const user = userEvent.setup();
    renderApp("/quality");
    await button("Sign in");
    await user.click(await button("Upload dataset"));
    await email();
    await user.keyboard("{Escape}");
    await waitFor(async () => {
      expect(await button("Upload dataset")).toHaveFocus();
    });
    await user.click(await button("Sign in"));
    await signInAs(user, MAIL);
    await account();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps the mapping when the session has ended, for the same person only", async () => {
    const view = await mapped();
    const { user, become } = view;
    const name = screen.getByRole("textbox", { name: "Workspace name" });
    await user.clear(name);
    await user.type(name, "Kept");
    become(null);
    await user.click(await button("Build workspace"));
    expect(await signInWindow()).toHaveAccessibleDescription(/^Your session has ended\./);
    await signInAs(user, MAIL);
    expect(await screen.findByRole("textbox", { name: "Workspace name" })).toHaveValue("Kept");

    become(null);
    await user.click(await button("Build workspace"));
    await signInWindow();
    await signInAs(user, "bob@example.com");
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toBeVisible();
    expect(screen.queryByText("Kept")).toBeNull();
  });

  it("comes back to the question when the session ended before a deletion", async () => {
    const { become, calls } = ingestServer({ uploads: [uploaded] });
    const user = userEvent.setup();
    renderApp(HERE);
    await user.click(await button("Delete workspace"));
    become(null);
    const question = await screen.findByRole("alertdialog");
    await user.click(within(question).getByRole("button", { name: "Delete workspace" }));
    await signInWindow();
    await signInAs(user, MAIL);
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("“orders” will be deleted");
    expect(calls.filter((c) => c.init?.method === "DELETE")).toHaveLength(1);
  });
});

describe("nothing is left for the next person", () => {
  const base = workspaces.workspaces[0]?.name ?? "";

  it("leaves the workspace at sign-out and forgets every answer about it", async () => {
    const { calls } = ingestServer({ uploads: [uploaded] });
    const user = userEvent.setup();
    const { router, client } = renderApp(HERE);
    await waitFor(async () => {
      expect(await screen.findByRole("combobox", { name: "Dataset" })).toHaveTextContent("orders");
    });
    expect(await datasets(user)).toContain("orders Uploaded");
    const cached = () => JSON.stringify(client.getQueryCache().getAll());
    expect(cached()).toContain(WORKSPACE_ID);
    const before = calls.length;
    await signOut(user);

    expect(router.state.location).toMatchObject({ pathname: "/quality", search: "" });
    await waitFor(async () => {
      expect(await button("Sign in")).toHaveFocus();
    });
    expect(await screen.findByRole("region", { name: "Data Health" })).toBeVisible();
    expect(screen.queryByText("orders")).toBeNull();
    expect(cached()).not.toContain(WORKSPACE_ID);
    // Nobody asks about it any more either: that would be a refusal in the console.
    const later = calls.slice(before);
    expect(later.some((c) => c.url.searchParams.get("profile") === WORKSPACE_ID)).toBe(false);
    expect(await datasets(user)).not.toContain("orders Uploaded");

    // The next one in this tab.
    await user.click(await button("Sign in"));
    await signInAs(user, "bob@example.com");
    expect(await account()).toHaveAccessibleName(/^Account: ?bob@example\.com$/);
    expect(await datasets(user)).toHaveLength(workspaces.workspaces.length);
    await act(() => router.navigate(HERE));
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no such data set.");
    // Signed in already: there is nothing more to offer than the base data set.
    expect(screen.queryByRole("button", { name: "Sign in" })).toBeNull();
    expect(await screen.findByRole("link", { name: `Open ${base}` })).toBeVisible();
  });

  it("keeps the page and its filters at sign-out on a built-in data set", async () => {
    ingestServer();
    const user = userEvent.setup();
    const { router } = renderApp("/quality?metric_id=profit");
    await signOut(user);
    expect(router.state.location.search).toBe("?metric_id=profit");
  });

  it("forgets a build that was left alone", async () => {
    const view = await mapped({ jobs: [jobAt("running", "raw")] });
    const { user } = view;
    await user.click(await button("Build workspace"));
    await screen.findByRole("heading", { name: "Build & verify" });
    await user.keyboard("{Escape}");
    expect(await screen.findByText(/build of “orders” was started/)).toBeInTheDocument();
    await signOut(user);
    expect(screen.queryByText(/“orders”/)).toBeNull();
    expect(JSON.stringify(view.client.getQueryCache().getAll())).not.toContain("orders.csv");
    await user.click(await button("Upload dataset"));
    await signInAs(user, MAIL);
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toBeVisible();
  });

  it("notices in this tab that another one has signed out", async () => {
    const { become } = ingestServer({ uploads: [uploaded] });
    const user = userEvent.setup();
    renderApp(HERE);
    expect(await account()).toBeVisible();
    await button("Delete workspace");
    become(null);
    comeBack();
    // The link stays, so that its owner can go on from here.
    const screenOf = await screen.findByRole("alert", { name: "Sign in to open this data set" });
    expect(screenOf).toHaveTextContent("your session may have ended");
    expect(screen.queryByText(/There is no such data set/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete workspace" })).toBeNull();
    const main = within(screen.getByRole("main"));
    await user.click(await main.findByRole("button", { name: "Sign in" }));
    await signInAs(user, MAIL);
    expect(await button("Delete workspace")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("asks for a sign-in when the session ended while a workspace was open", async () => {
    // The server answers about an own workspace to a guest as to a stranger: 404, not 401.
    let ended = false;
    const { become, to } = ingestServer({
      uploads: [uploaded],
      overrides: {
        "/overview": () =>
          ended ? refuse(404, "unknown_profile", "There is no such data set.") : fixtures.overview,
      },
    });
    const user = userEvent.setup();
    const { router } = renderApp(HERE);
    await button("Delete workspace");
    const asked = to("/auth/me").length;
    ended = true;
    become(null);
    // No return to the tab, only the next page: its refusal is what tells the application.
    await user.click(screen.getByRole("link", { name: /^Overview/ }));
    const screenOf = await screen.findByRole("alert", { name: "Sign in to open this data set" });
    expect(to("/auth/me").length).toBe(asked + 1);
    expect(await button("Upload dataset")).toBeVisible();
    expect(screen.queryByRole("button", { name: /^Account/ })).toBeNull();
    // The other way out keeps the page and leaves the data set.
    await user.click(await within(screenOf).findByRole("link", { name: `Open ${base}` }));
    expect(router.state.location).toMatchObject({ pathname: "/", search: "" });
  });

  it("does not offer a sign-in for a built-in data set that is unknown", async () => {
    ingestServer({
      user: null,
      overrides: {
        "/meta/schema": ({ url }) =>
          url.searchParams.get("profile")
            ? refuse(404, "unknown_profile", "There is no such data set.")
            : fixtures.meta,
      },
    });
    renderApp("/quality?profile=nothing");
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no such data set.");
    expect(within(screen.getByRole("main")).queryByRole("button", { name: "Sign in" })).toBeNull();
  });

  it("drops the data when somebody else signed in in another tab", async () => {
    const { become } = ingestServer({ uploads: [uploaded] });
    renderApp(HERE);
    await button("Delete workspace");
    become(person("bob"));
    comeBack();
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no such data set.");
    expect(await account()).toHaveAccessibleName(/^Account: ?bob@example\.com$/);
  });

  it("stops an upload that is under way when somebody else signed in in another tab", async () => {
    const { become, to } = ingestServer({
      overrides: { "/ingest/upload": () => new Promise(() => undefined) },
    });
    const user = userEvent.setup();
    renderApp("/quality");
    await account();
    await user.click(await button("Upload dataset"));
    await give(user);
    expect(await screen.findByText(/^Reading “orders.csv”/)).toBeVisible();
    become(person("bob"));
    comeBack();
    await waitFor(() => {
      expect(screen.queryByText(/orders\.csv/)).toBeNull();
    });
    expect(to("/ingest/upload")[0]?.init?.signal?.aborted).toBe(true);
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toBeVisible();
  });

  it("asks for nothing again when the same person is still there", async () => {
    const { to } = ingestServer({ user: ann, uploads: [uploaded] });
    renderApp(HERE);
    await button("Delete workspace");
    const [asked, lists] = [to("/auth/me").length, to("/workspaces").length];
    comeBack();
    await waitFor(() => {
      expect(to("/auth/me").length).toBeGreaterThan(asked);
    });
    expect(to("/workspaces")).toHaveLength(lists);
  });
});

it("offers a guest to sign in only where a link leads to a workspace", async () => {
  ingestServer({ user: null });
  const { router } = renderApp(HERE);
  await screen.findByRole("alert");
  const main = () => within(screen.getByRole("main"));
  expect(await main().findByRole("button", { name: "Sign in" })).toBeVisible();
  await act(() => router.navigate("/quality"));
  expect((await screen.findAllByText(fixtures.meta.profile.data_label)).length).toBeGreaterThan(0);
  expect(main().queryByRole("button", { name: "Sign in" })).toBeNull();
});
