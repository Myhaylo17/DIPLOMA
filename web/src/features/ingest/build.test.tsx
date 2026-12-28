/** The last step of the upload wizard: the job, its end, and what happens after closing. */
import { act, screen, waitFor, within } from "@testing-library/react";
import { building, button, COUNTS, jobAt, refuse, wizard, WORKSPACE_ID } from "@/test/ingest";

describe("step 3: the build", () => {
  beforeEach(() => {
    vi.useFakeTimers({
      shouldAdvanceTime: true,
      toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"],
    });
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  const tick = (ms = 1100) => act(() => vi.advanceTimersByTimeAsync(ms));
  const stage = (name: string) =>
    within(screen.getByRole("list", { name: "Stages" }))
      .getAllByRole("listitem")
      .find((li) => li.textContent.startsWith(name));

  const DONE = jobAt("succeeded", "publish", { ...COUNTS, notes: ["What-If is not available."] });

  it("follows the job to its end, stops asking and opens the workspace", async () => {
    const { user, to, router } = await building({
      jobs: [jobAt("queued", null), jobAt("running", "dq_gate"), DONE],
    });
    expect(await screen.findByText(/Another build runs first/)).toBeVisible();
    await tick();
    expect(await screen.findByText("Stage 3 of 6: DQ Gate")).toBeVisible();
    expect(stage("Bronze")).toHaveTextContent("Done");
    expect(stage("DQ Gate")).toHaveTextContent("Running");
    expect(stage("Gold")).toHaveTextContent("Waiting");
    await tick();
    expect(await screen.findByText("“orders” is ready.")).toBeVisible();
    const report = within(await wizard());
    expect(report.getByText("Rows read").parentElement).toHaveTextContent("1,204");
    expect(report.getByText("Quarantined").parentElement).toHaveTextContent("242.0%");
    expect(screen.getByRole("row", { name: "F01 Date is missing 24" })).toBeVisible();
    expect(screen.getByText("What-If is not available.")).toBeVisible();
    const asked = to("/ingest/jobs/job1").length;
    await tick(5000);
    expect(to("/ingest/jobs/job1")).toHaveLength(asked);

    await user.click(await button("Open workspace"));
    expect(router.state.location.search).toBe(`?profile=${WORKSPACE_ID}`);
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => {
      expect(screen.getByRole("combobox", { name: "Dataset" })).toHaveTextContent("orders");
    });
  });

  it("explains a failure and goes back to the mapping with everything kept", async () => {
    const error = { code: "no_valid_rows", message: "No row passed the checks." };
    const { user, to } = await building({
      jobs: [jobAt("failed", "dq_gate", { ...COUNTS, error })],
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("No row passed the checks.");
    expect(stage("DQ Gate")).toHaveTextContent("Failed");
    expect(screen.getByText("Rows read")).toBeVisible();
    await tick(3000);
    expect(to("/ingest/jobs/job1")).toHaveLength(1);
    await user.click(await button("Change mapping"));
    expect(await screen.findByRole("combobox", { name: "Date: day" })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Workspace name" })).toHaveValue("orders");
    expect(to("/ingest/upload")).toHaveLength(1);
  });

  it("stops asking about the job after closing and waits for the list instead", async () => {
    const { user, to, publish } = await building({ jobs: [jobAt("running", "raw")] });
    expect(await screen.findByText(/You can close this window/)).toBeVisible();
    await user.keyboard("{Escape}");
    const asked = to("/ingest/jobs/job1").length;
    expect(await screen.findByText(/build of “orders” was started/)).toBeInTheDocument();
    publish();
    await tick(5000);
    expect(to("/ingest/jobs/job1")).toHaveLength(asked);
    expect(await screen.findByText(/“orders” is ready/)).toBeInTheDocument();
    const lists = to("/workspaces").length;
    await tick(10_000);
    expect(to("/workspaces")).toHaveLength(lists);
    // Done with that one: the window starts from the beginning.
    await user.click(await button("Upload dataset"));
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toBeVisible();
  });

  it("comes back to a build that still runs", async () => {
    const { user } = await building({ jobs: [jobAt("running", "raw")] });
    await user.keyboard("{Escape}");
    await user.click(await button("Upload dataset"));
    expect(await screen.findByText("Stage 1 of 6: Raw")).toBeVisible();
  });

  it("keeps asking after an error and recovers", async () => {
    const { user } = await building({
      jobs: [() => refuse(500, "internal_error", "Boom."), jobAt("running", "raw")],
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Boom.");
    await tick(3100);
    expect(await screen.findByText("Stage 1 of 6: Raw")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
    await user.keyboard("{Escape}");
  });

  it("leads to the first step when the server has forgotten the job", async () => {
    const { user, to } = await building({
      jobs: [() => refuse(404, "unknown_job", "This build has expired.")],
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("This build has expired.");
    await tick(5000);
    expect(to("/ingest/jobs/job1")).toHaveLength(1);
    await user.click(await button("Choose a file"));
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toHaveFocus();
  });

  it("deletes the new workspace after a question, or returns to it", async () => {
    const { user, calls } = await building({ jobs: [DONE] });
    await user.click(await button("Delete workspace"));
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("“orders” will be deleted");
    await user.click(await button("Cancel"));
    expect(await screen.findByText("“orders” is ready.")).toBeVisible();
    await user.click(await button("Delete workspace"));
    const question = await screen.findByRole("alertdialog");
    await user.click(within(question).getByRole("button", { name: "Delete workspace" }));
    expect(await screen.findByText("“orders” was deleted.")).toBeInTheDocument();
    expect(calls.filter((c) => c.init?.method === "DELETE")).toHaveLength(1);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
