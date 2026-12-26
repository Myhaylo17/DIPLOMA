/** What changed behind a factor that has one value for the whole selection (A-053). */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ConcentrationResponse, SharedBreakdown } from "@/api/types";
import { number, relativeChange } from "@/lib/format";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { breakdownsOf } from "./SharedBreakdown";

const { concentration } = fixtures;
const shared = concentration.scopes.filter((s) => s.verdict === "shared_factor");
const [one, two] = [1, 2].map((n) =>
  shared.find((s) => breakdownsOf(concentration, s.id).length === n),
);
if (!one || !two) throw new Error("fixture without a factor of one and one of two measures");
const located = concentration.scopes.find(
  (s) => !["total", ...shared.map((f) => f.id)].includes(s.id),
);
const at = (scope: string) => `/tree?view=concentration&conc_scope=${scope}`;
const mock = (change: (data: ConcentrationResponse) => Partial<ConcentrationResponse>) =>
  mockApi({
    "/decomposition/concentration": () => ({ ...concentration, ...change(concentration) }),
  });
const box = () => screen.findByTestId("shared-breakdown");
const nameOf = (b: SharedBreakdown) => `${b.measure_label} by ${b.dimension_label}`;
const text = (n: number) => number(n, { digits: 0 });

describe("the breakdown of a shared factor", () => {
  it("shows every measure of the factor with its rows, its total and the metadata's names", async () => {
    mockApi();
    renderApp(at(two.id));
    const section = await box();
    const measures = breakdownsOf(concentration, two.id);
    expect(within(section).getAllByRole("table")).toHaveLength(2);
    for (const measure of measures) {
      const table = within(section).getByRole("table", { name: nameOf(measure) });
      const lines = within(table).getAllByRole("row");
      expect(lines).toHaveLength(measure.rows.length + 2);
      expect(
        within(table).getByRole("columnheader", { name: measure.dimension_label }),
      ).toBeVisible();
      for (const [i, row] of [...measure.rows, { ...measure.total, label: "Total" }].entries()) {
        const line = lines[i + 1] as HTMLElement;
        expect(within(line).getByRole("rowheader")).toHaveTextContent(row.label);
        const figures = within(line).getAllByRole("button", { name: /Explain this number/ });
        expect(figures).toHaveLength(4);
        expect(figures[0]).toHaveTextContent(text(row.p0.value));
        expect(figures[1]).toHaveTextContent(text(row.p1.value));
        // An arrow and a sign: the direction does not rest on a colour.
        expect(figures[2]).toHaveTextContent(row.delta.value > 0 ? /^▲\+/ : /^▼−/);
        expect(figures[3]).toHaveTextContent(
          relativeChange(row.delta_pct?.value ?? null, row.p0.value),
        );
      }
    }
    expect(section).toHaveTextContent("not a split of the effect");
  });

  it("shows only the measures of the chosen factor", async () => {
    mockApi();
    renderApp(at(one.id));
    expect(within(await box()).getAllByRole("table")).toHaveLength(1);
  });

  it("opens the explanation of a figure with its own key", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    renderApp(at(one.id));
    const total = breakdownsOf(concentration, one.id)[0]?.total;
    await user.click(within(await box()).getByRole("button", { name: /^Total, Change:/ }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    const asked = calls.find((c) => c.url.pathname.includes("/lineage/explain/"));
    expect(decodeURIComponent(asked?.url.pathname.split("/").at(-1) ?? "")).toBe(
      total?.delta.explain_key,
    );
  });

  it("shows the note about the length of the periods at the tables, and once", async () => {
    mockApi();
    const { unmount } = renderApp(at(one.id));
    const note = concentration.notices.find((n) => n.code === "period_length_mismatch");
    expect(within(await box()).getByText(note?.message ?? "none")).toBeInTheDocument();
    expect(screen.getAllByText(note?.message ?? "none")).toHaveLength(1);
    unmount();

    mock((d) => ({ notices: d.notices.filter((n) => n.code !== "period_length_mismatch") }));
    renderApp(at(one.id));
    expect(await box()).not.toHaveTextContent("period alone");
  });

  it("shows a dash where a change has no percentage", async () => {
    mock((d) => ({
      shared_factor_breakdown: d.shared_factor_breakdown.map((b) => ({
        ...b,
        rows: b.rows.map((r) => ({ ...r, delta_pct: null })),
      })),
    }));
    renderApp(at(one.id));
    const [, first] = within(await box()).getAllByRole("row");
    expect(
      within(first as HTMLElement)
        .getAllByRole("cell")
        .at(-1),
    ).toHaveTextContent("—");
  });

  it("adds nothing for an empty list, for a located factor and for the total", async () => {
    mock(() => ({ shared_factor_breakdown: [] }));
    const { unmount } = renderApp(at(one.id));
    expect(await screen.findByTestId("verdict-meaning")).toBeInTheDocument();
    expect(screen.queryByTestId("shared-breakdown")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^What changed behind/ })).not.toBeInTheDocument();
    unmount();

    for (const scope of [located?.id ?? "", "total"]) {
      mockApi();
      const view = renderApp(at(scope));
      expect(await screen.findByTestId("verdict-meaning")).toBeInTheDocument();
      expect(screen.queryByTestId("shared-breakdown")).not.toBeInTheDocument();
      view.unmount();
    }
  });

  it("is reached from the table of factors by keyboard, which moves the focus to it", async () => {
    const user = userEvent.setup();
    mockApi();
    const { router } = renderApp(at("total"));
    const open = await screen.findByRole("button", { name: `What changed behind ${two.label}` });
    open.focus();
    await user.keyboard("{Enter}");
    const section = await box();
    await waitFor(() => {
      expect(section).toHaveFocus();
    });
    expect(new URLSearchParams(router.state.location.search).get("conc_scope")).toBe(two.id);
  });
});
