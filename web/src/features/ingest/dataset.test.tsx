/** The selector of data sets and the deletion of the one on screen. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { workspaces } from "@/test/api";
import { ingestServer, refuse, uploaded, WORKSPACE_ID } from "@/test/ingest";
import { choose, renderApp } from "@/test/render";

const [base, second] = workspaces.workspaces;
if (!base || !second) throw new Error("fixture without data sets");
const HERE = `/quality?profile=${WORKSPACE_ID}`;
const dataset = () => screen.findByRole("combobox", { name: "Dataset" });

describe("the data set selector", () => {
  it("lists the protected data sets first, then the uploads", async () => {
    const answer = { ...workspaces, workspaces: [uploaded, ...workspaces.workspaces] };
    ingestServer({ overrides: { "/workspaces": () => answer } });
    const user = userEvent.setup();
    renderApp();
    await waitFor(async () => {
      expect(await dataset()).toHaveTextContent(base.name);
    });
    await user.click(await dataset());
    const names = (await screen.findAllByRole("option")).map((o) => o.textContent);
    expect(names).toEqual([
      `${base.name} Protected`,
      `${second.name} Protected`,
      "orders Uploaded",
    ]);
    // The base data set cannot be deleted.
    expect(screen.queryByRole("button", { name: "Delete workspace" })).toBeNull();
  });

  it("switches through the link and leaves the scope of the other data set behind", async () => {
    ingestServer({ uploads: [uploaded] });
    const user = userEvent.setup();
    const { router } = renderApp("/quality?metric_id=profit&rule_code=R01");
    await screen.findByRole("heading", { level: 1 });
    await choose(user, "Dataset", /^orders/);
    expect(router.state.location).toMatchObject({
      pathname: "/quality",
      search: `?profile=${WORKSPACE_ID}`,
    });
    await waitFor(async () => {
      expect(await dataset()).toHaveTextContent("orders");
    });
    expect((await screen.findAllByText("Uploaded data")).length).toBeGreaterThan(0);
  });

  it("falls back to the built-in profiles when the list does not load", async () => {
    ingestServer({
      uploads: [uploaded],
      overrides: { "/workspaces": () => refuse(500, "internal_error", "Boom.") },
    });
    const user = userEvent.setup();
    renderApp(HERE);
    await waitFor(async () => {
      expect(await dataset()).toHaveTextContent("orders");
    });
    await user.click(await dataset());
    const names = (await screen.findAllByRole("option")).map((o) => o.textContent);
    expect(names).toEqual([base.name, second.name, "orders"]);
  });

  it("offers the base data set when the link names a workspace that is gone", async () => {
    ingestServer();
    const user = userEvent.setup();
    const { router } = renderApp(HERE);
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no such data set.");
    await user.click(await screen.findByRole("link", { name: `Open ${base.name}` }));
    expect(router.state.location).toMatchObject({ pathname: "/quality", search: "" });
  });
});

describe("deleting the workspace on screen", () => {
  it("asks first, then shows the base data set and asks nothing about the deleted one", async () => {
    const server = ingestServer({ uploads: [uploaded] });
    const user = userEvent.setup();
    const { router } = renderApp(HERE);
    await user.click(await screen.findByRole("button", { name: "Delete workspace" }));
    const question = await screen.findByRole("alertdialog");
    expect(question).toHaveTextContent("“orders” will be deleted");
    expect(within(question).getByRole("button", { name: "Cancel" })).toHaveFocus();
    const before = server.calls.length;
    await user.click(within(question).getByRole("button", { name: "Delete workspace" }));

    expect(await screen.findByText("“orders” was deleted.")).toBeInTheDocument();
    await waitFor(async () => {
      expect(await dataset()).toHaveTextContent(base.name);
    });
    expect(router.state.location).toMatchObject({ pathname: "/quality", search: "" });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Upload dataset" })).toHaveFocus();
    const later = server.calls.slice(before);
    expect(later.filter((c) => c.init?.method === "DELETE")).toHaveLength(1);
    expect(later.some((c) => c.url.searchParams.get("profile") === WORKSPACE_ID)).toBe(false);
    // Its answers are forgotten: the old link asks again and is told that it is gone.
    await router.navigate(HERE);
    expect(await screen.findByRole("alert")).toHaveTextContent("There is no such data set.");
  });

  it("changes nothing after Cancel", async () => {
    const server = ingestServer({ uploads: [uploaded] });
    const user = userEvent.setup();
    const { router } = renderApp(HERE);
    const button = await screen.findByRole("button", { name: "Delete workspace" });
    await user.click(button);
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(router.state.location.search).toBe(`?profile=${WORKSPACE_ID}`);
    expect(server.calls.some((c) => c.init?.method === "DELETE")).toBe(false);
    await waitFor(() => {
      expect(button).toHaveFocus();
    });
  });

  it("shows why it did not work and takes a workspace that is already gone as deleted", async () => {
    let code = "internal_error";
    ingestServer({
      uploads: [uploaded],
      overrides: {
        [`/workspaces/${WORKSPACE_ID}`]: () =>
          code === "internal_error"
            ? refuse(500, code, "The file is in use.")
            : refuse(404, code, "Unknown."),
      },
    });
    const user = userEvent.setup();
    const { router } = renderApp(HERE);
    await user.click(await screen.findByRole("button", { name: "Delete workspace" }));
    const question = await screen.findByRole("alertdialog");
    const confirm = within(question).getByRole("button", { name: "Delete workspace" });
    await user.click(confirm);
    expect(await within(question).findByRole("alert")).toHaveTextContent("The file is in use.");
    expect(router.state.location.search).toContain(WORKSPACE_ID);
    code = "unknown_workspace";
    await user.click(confirm);
    await waitFor(() => {
      expect(router.state.location.search).toBe("");
    });
  });
});
