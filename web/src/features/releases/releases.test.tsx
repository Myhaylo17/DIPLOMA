import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReleaseDiff, ReleaseDiffResponse } from "@/api/types";
import { byUnit, date, month, residual } from "@/lib/format";
import { type Call, fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import { downloadReport, type Report } from "@/lib/excel";
import { LIVE, monthsOption, OLDER, olderOf, stagesOf } from "./releases";
import { releaseWaterfallOption } from "./waterfall";

vi.mock("@/lib/excel", { spy: true });

const { meta, releaseDiff: response } = fixtures;
const { diff } = response;
if (!diff) throw new Error("fixture without a comparison");
const revisedMonth = diff.months.find((m) => m.revised);
if (!revisedMonth) throw new Error("fixture without a revised month");
const older = olderOf(response);
const live = response.releases.find((r) => r.live);
if (!older || !live) throw new Error("fixture without both releases");

const answer = (patch: Partial<ReleaseDiffResponse>) => () => ({ ...response, ...patch });
const diffWith = (patch: Partial<ReleaseDiff>) => answer({ diff: { ...diff, ...patch } });
const asked = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/release-diff"));
const last = (calls: Call[]) => asked(calls).at(-1)?.url.searchParams;
const entry = diff.metrics.find((m) => m.id === response.metric_id);
const zero = (num: ReleaseDiff["change"]) => ({ ...num, value: 0 });

/** The formatters join the amount and the currency with a no-break space. */
const plain = (text: string) => text.replace(/\u00a0/g, " ");

async function verdict() {
  return within(await screen.findByRole("region", { name: "Verdict" }));
}

describe("Release Diff page", () => {
  it("names both releases with version, run and date", async () => {
    mockApi();
    renderApp("/releases");
    await verdict();
    const cards = [
      [OLDER, older],
      [LIVE, live],
    ] as const;
    for (const [name, release] of cards) {
      const card = screen.getByRole("region", { name });
      expect(card).toHaveTextContent(release.version);
      expect(card).toHaveTextContent(`run ${release.run_id ?? ""}`);
      expect(card).toHaveTextContent(`as of ${date(release.as_of ?? "")}`);
    }
  });

  it("lets the API choose the older release until the link names one", async () => {
    const calls = mockApi();
    renderApp("/releases");
    await verdict();
    expect(last(calls)?.has("base_version")).toBe(false);
    expect(last(calls)?.get("metric_id")).toBe(response.metric_id);
  });

  it("says how many months changed and by how much in total", async () => {
    mockApi();
    renderApp("/releases");
    const view = await verdict();
    const revised = entry?.revised_months.value ?? NaN;
    const heading = view.getByRole("heading");
    expect(heading).toHaveTextContent(
      new RegExp(`^${revised} of ${diff.months.length} shared months? changed: net`),
    );
    expect(heading).toHaveTextContent(
      plain(byUnit(entry?.change.value ?? NaN, response.unit, { signed: true })),
    );
    expect(view.getByText(/can still show a net change of 0/)).toBeVisible();
  });

  it("names new and dropped months apart from the revisions", async () => {
    mockApi();
    renderApp("/releases");
    const view = await verdict();
    const listed = (text: RegExp, months: string[]) => {
      if (months.length === 0) {
        expect(view.queryByText(text)).not.toBeInTheDocument();
        return;
      }
      const item = view.getByText(text);
      expect(item).toHaveTextContent(months.map(month).join(", "));
      expect(item).toHaveTextContent("not a revision");
    };
    listed(/^Only in the live release/, diff.new_months);
    listed(/^Only in the older release/, diff.dropped_months);
  });

  it("summarises every metric with its revised months and net change", async () => {
    mockApi();
    renderApp("/releases");
    const table = await screen.findByRole("region", {
      name: "Revised months and net change of every metric",
    });
    expect(within(table).getAllByRole("row")).toHaveLength(diff.metrics.length + 1);
    for (const m of diff.metrics) expect(within(table).getByText(m.label)).toBeVisible();
  });

  it("shows the waterfall with its steps and a residual of nothing", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/releases");
    await user.click(await screen.findByRole("button", { name: /^Show as table.*Steps from/ }));
    const table = screen.getByRole("region", { name: /^Steps from the older/ });
    expect(within(table).getAllByRole("row")).toHaveLength(stagesOf(diff).length + 1);
    expect(screen.getByTestId("release-residual")).toHaveTextContent(
      plain(residual(diff.residual.value, response.unit)),
    );
    expect(screen.queryByText("Part of the change is not explained")).not.toBeInTheDocument();
  });

  it("warns only when the residual is not zero", async () => {
    mockApi({
      "/audit/release-diff": diffWith({ residual: { ...diff.residual, value: 12.5 } }),
    });
    renderApp("/releases");
    expect(await screen.findByText("Part of the change is not explained")).toBeVisible();
  });

  it("breaks the revision down by dimension and lists the largest segments", async () => {
    mockApi();
    renderApp("/releases");
    for (const b of diff.by_dimension) {
      const table = await screen.findByRole("region", {
        name: `Revision of ${response.metric_label} by ${b.label}`,
      });
      expect(within(table).getAllByRole("row")).toHaveLength(b.rows.length + 1);
    }
    const segments = screen.getByRole("region", { name: /^Largest revised segments/ });
    expect(within(segments).getAllByRole("row")).toHaveLength(diff.segments.length + 1);
  });

  it("offers every open table as an Excel report", async () => {
    mockApi();
    renderApp("/releases");
    await screen.findByRole("region", { name: /^Largest revised segments/ });
    const exports = screen.getAllByRole("button", { name: "Export Excel" });
    // The metrics, one table per dimension and the segments; the chart tables are still closed.
    expect(exports).toHaveLength(2 + diff.by_dimension.length);
    for (const button of exports) expect(button).toBeEnabled();
  });

  it("shows the notices of the API", async () => {
    mockApi({
      "/audit/release-diff": answer({
        notices: [{ code: "different_run", message: "The runs differ.", context: {} }],
      }),
    });
    renderApp("/releases");
    expect(await screen.findByText("The runs differ.")).toBeVisible();
  });

  it("explains a number", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    renderApp("/releases");
    const heading = (await verdict()).getByRole("heading");
    await user.click(within(heading).getAllByRole("button")[0] as HTMLElement);
    await screen.findByRole("dialog", { name: fixtures.explain.title });
    const key = entry?.revised_months.explain_key ?? "";
    expect(
      calls.some((c) => c.url.pathname === `/api/v1/lineage/explain/${encodeURIComponent(key)}`),
    ).toBe(true);
  });
});

describe("choosing a month", () => {
  it("takes a revised month from the table with the keyboard and goes back to all", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/releases");
    await user.click(await screen.findByRole("button", { name: /^Show as table.*per month/ }));
    const button = screen.getByRole("button", { name: `Show ${month(revisedMonth.month)} only` });
    button.focus();
    await user.keyboard("{Enter}");
    expect(new URLSearchParams(router.state.location.search).get("release_month")).toBe(
      revisedMonth.month,
    );
    await waitFor(() => {
      expect(last(calls)?.get("month")).toBe(revisedMonth.month);
    });
    await choose(user, "Month", "All months");
    await waitFor(() => {
      expect(router.state.location.search).not.toContain("release_month");
    });
    expect(screen.getByRole("combobox", { name: /^Month/ })).toHaveTextContent("All months");
  });

  it("leaves an unchanged month without a button", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/releases");
    await user.click(await screen.findByRole("button", { name: /^Show as table.*per month/ }));
    for (const m of diff.months.filter((x) => !x.revised)) {
      expect(
        screen.queryByRole("button", { name: `Show ${month(m.month)} only` }),
      ).not.toBeInTheDocument();
    }
  });

  it("starts from the month in the link", async () => {
    const calls = mockApi();
    renderApp(`/releases?release_month=${revisedMonth.month}`);
    await verdict();
    expect(last(calls)?.get("month")).toBe(revisedMonth.month);
    expect(screen.getByRole("combobox", { name: /^Month/ })).toHaveTextContent(
      month(revisedMonth.month),
    );
  });
});

describe("choosing the older release", () => {
  const other = { ...older, version: "fedcba9876543210", run_id: "run-other" };

  it("takes another release and drops the month", async () => {
    const calls = mockApi({
      "/audit/release-diff": answer({ releases: [...response.releases, other] }),
    });
    const user = userEvent.setup();
    const { router } = renderApp(`/releases?release_month=${revisedMonth.month}`);
    await verdict();
    await choose(user, "Compare live with", /run-other/);
    await waitFor(() => {
      expect(last(calls)?.get("base_version")).toBe(other.version);
    });
    const link = new URLSearchParams(router.state.location.search);
    expect(link.get("base_version")).toBe(other.version);
    expect(link.has("release_month")).toBe(false);
  });
});

describe("states", () => {
  it("is calm when there is only one release", async () => {
    mockApi({
      "/audit/release-diff": answer({
        status: "single_release",
        message: "The archive starts with the next publication of different data.",
        diff: null,
        base_version: null,
        releases: [live],
      }),
    });
    renderApp("/releases");
    const region = await screen.findByRole("region", { name: "Only one release" });
    expect(region).toHaveTextContent("The archive starts with the next publication");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: /^Compare live with/ })).not.toBeInTheDocument();
    expect(screen.queryByText(older.version)).not.toBeInTheDocument();
  });

  it("gives the reason of an incompatible release and keeps the picker", async () => {
    mockApi({
      "/audit/release-diff": answer({
        status: "incompatible",
        message: "The older release lacks a column.",
        diff: null,
      }),
    });
    renderApp("/releases");
    const region = await screen.findByRole("region", { name: "Not comparable" });
    expect(region).toHaveTextContent("The older release lacks a column.");
    expect(screen.getByRole("combobox", { name: /^Compare live with/ })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says that nothing changed and shows no factors", async () => {
    mockApi({
      "/audit/release-diff": diffWith({
        revised_months: zero(diff.revised_months),
        change: zero(diff.change),
        metrics: diff.metrics.map((m) => ({
          ...m,
          revised_months: zero(m.revised_months),
          change: zero(m.change),
        })),
        months: diff.months.map((m) => ({ ...m, revised: false, change: zero(m.change) })),
        segments: [],
        by_dimension: [],
      }),
    });
    renderApp("/releases");
    const view = await verdict();
    expect(view.getByRole("heading")).toHaveTextContent(
      `${response.metric_label} did not change in the ${diff.months.length} shared months.`,
    );
    expect(view.getByText("Neither did any other metric of this profile.")).toBeVisible();
    expect(screen.queryByText("Which factor moved")).not.toBeInTheDocument();
    expect(screen.queryByText("Largest revised segments")).not.toBeInTheDocument();
  });

  it("names the other metrics that were revised when the chosen one was not", async () => {
    const [changed] = diff.metrics.filter((m) => m.id !== response.metric_id);
    if (!changed) throw new Error("fixture with one metric");
    const count = (value: number) => ({ ...diff.revised_months, value });
    mockApi({
      "/audit/release-diff": diffWith({
        revised_months: count(0),
        metrics: diff.metrics.map((m) => ({
          ...m,
          revised_months: count(m.id === changed.id ? 1 : 0),
        })),
        months: diff.months.map((m) => ({ ...m, revised: false })),
      }),
    });
    renderApp("/releases");
    const view = await verdict();
    expect(view.getByRole("heading")).toHaveTextContent(`${response.metric_label} did not change`);
    expect(view.getByText(/^Other metrics were revised:/)).toHaveTextContent(changed.label);
    expect(view.queryByText(/^Neither did/)).not.toBeInTheDocument();
  });

  it("limits the verdict to the filters of the link", async () => {
    mockApi();
    const [dimension] = meta.dimensions;
    const filters = JSON.stringify({ [dimension?.id ?? ""]: [dimension?.values[0]] });
    renderApp(`/releases?filters=${encodeURIComponent(filters)}`);
    expect((await verdict()).getByRole("heading")).toHaveTextContent("for the chosen filters");
  });

  it("says that nothing can be compared without a shared month", async () => {
    mockApi({
      "/audit/release-diff": diffWith({
        revised_months: zero(diff.revised_months),
        metrics: diff.metrics.map((m) => ({ ...m, revised_months: zero(m.revised_months) })),
        months: [],
        segments: [],
        by_dimension: [],
      }),
    });
    renderApp("/releases");
    const view = await verdict();
    expect(view.getByRole("heading")).toHaveTextContent(
      "The two releases have no month in common.",
    );
    expect(screen.queryByText(/did not change|Neither did/)).not.toBeInTheDocument();
    expect(screen.queryByText("Revisions by metric")).not.toBeInTheDocument();
  });

  it("keeps the month picker for a metric without revisions", async () => {
    mockApi({
      "/audit/release-diff": answer({
        month: revisedMonth.month,
        diff: { ...diff, months: diff.months.map((m) => ({ ...m, revised: false })) },
      }),
    });
    renderApp(`/releases?release_month=${revisedMonth.month}`);
    await verdict();
    expect(screen.getByRole("combobox", { name: /^Month/ })).toBeVisible();
  });

  it("exports the months a table covers, not the picked one", async () => {
    const download = vi.mocked(downloadReport).mockResolvedValue();
    mockApi({ "/audit/release-diff": answer({ month: revisedMonth.month }) });
    const user = userEvent.setup();
    renderApp(`/releases?release_month=${revisedMonth.month}`);
    const months = async (region: string | RegExp) => {
      const table = await screen.findByRole("region", { name: region });
      await user.click(
        within(table.parentElement as HTMLElement).getByRole("button", { name: "Export Excel" }),
      );
      const report = download.mock.lastCall?.[0] as Report;
      return report.facts.find(([name]) => name === "Months")?.[1];
    };
    expect(await months("Revised months and net change of every metric")).toBe("All shared months");
    expect(await months(/^Largest revised segments/)).toBe(month(revisedMonth.month));
  });

  it("does not scroll past the releases when it opens", async () => {
    const scroll = vi.spyOn(Element.prototype, "scrollIntoView");
    mockApi();
    renderApp("/releases");
    await screen.findByRole("region", { name: "Revised months and net change of every metric" });
    expect(scroll).not.toHaveBeenCalled();
    scroll.mockRestore();
  });

  it("keeps a revised month whose segments offset each other", async () => {
    const offsetting = diff.months.map((m) =>
      m.revised ? { ...m, comparison: m.base, change: zero(m.change) } : m,
    );
    mockApi({
      "/audit/release-diff": diffWith({
        months: offsetting,
        change: zero(diff.change),
        metrics: diff.metrics.map((m) =>
          m.id === response.metric_id ? { ...m, change: zero(m.change) } : m,
        ),
      }),
    });
    const user = userEvent.setup();
    renderApp("/releases");
    const view = await verdict();
    const heading = view.getByRole("heading");
    expect(heading).toHaveTextContent(
      new RegExp(`^${entry?.revised_months.value ?? NaN} of ${diff.months.length} shared`),
    );
    expect(heading).toHaveTextContent(plain(byUnit(0, response.unit, { signed: true })));
    await user.click(await screen.findByRole("button", { name: /^Show as table.*per month/ }));
    expect(
      screen.getByRole("button", { name: `Show ${month(revisedMonth.month)} only` }),
    ).toBeVisible();
  });

  it("gives the text of the API for an unknown release and leads back", async () => {
    const calls = mockApi({
      "/audit/release-diff": ({ url }) =>
        url.searchParams.has("base_version")
          ? new Response(
              JSON.stringify({
                code: "unknown_release",
                message: "No such release is kept.",
                trace_id: "t1",
              }),
              { status: 422 },
            )
          : response,
    });
    const user = userEvent.setup();
    const { router } = renderApp("/releases?base_version=0000000000000000");
    expect(await screen.findByRole("alert")).toHaveTextContent("No such release is kept.");
    await user.click(screen.getByRole("button", { name: /^Back to the newest release/ }));
    await verdict();
    expect(router.state.location.search).toBe("");
    expect(last(calls)?.has("base_version")).toBe(false);
  });

  it("shows a loading state before the answer", async () => {
    mockApi({ "/audit/release-diff": () => new Promise(() => undefined) });
    renderApp("/releases");
    expect(await screen.findByRole("status", { name: "Loading" })).toBeVisible();
  });

  it("is in the sidebar of the audit zone", async () => {
    mockApi();
    renderApp("/releases");
    await verdict();
    expect(screen.getByRole("link", { name: /^Release Diff/ })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("heading", { level: 1, name: "Release Diff" })).toBeInTheDocument();
  });
});

describe("chart data", () => {
  it("draws one bar per shared month and marks the revised ones", () => {
    const option = monthsOption(response, diff, "good-up", undefined);
    const [bars, marks] = option.series as { data: unknown[] }[];
    expect(bars?.data).toHaveLength(diff.months.length);
    expect(marks?.data.filter((v) => v !== null)).toHaveLength(
      diff.months.filter((m) => m.revised).length,
    );
  });

  it("walks from the older value to the live one", () => {
    const stages = stagesOf(diff);
    expect(stages[0]?.to).toBe(diff.base_value.value);
    const effects = stages.filter((s) => s.kind === "step").map((s) => s.num.value);
    const total = effects.reduce((a, b) => a + b, diff.base_value.value);
    expect(total + diff.residual.value).toBeCloseTo(diff.comparison_value.value, 2);
    expect(stages.at(-1)?.to).toBe(diff.comparison_value.value);
  });

  it("leaves out an entry/exit term of nothing", () => {
    const effects = diff.effects.map((e) =>
      e.kind === "entry_exit" ? { ...e, value: zero(e.value) } : e,
    );
    const stages = stagesOf({ ...diff, effects });
    expect(stages.some((s) => s.id === "entry_exit")).toBe(false);
  });

  it("builds a waterfall option with a tooltip per step", () => {
    const option = releaseWaterfallOption(diff, {
      unit: response.unit,
      older,
      live,
      tone: () => "neutral",
    });
    expect(option.series).toHaveLength(1);
  });
});
