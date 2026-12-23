import { screen } from "@testing-library/react";
import type { OverviewResponse } from "@/api/types";
import userEvent from "@testing-library/user-event";
import { fixtures, mockApi } from "@/test/api";
import { changeByUnit } from "@/lib/format";
import { valueLabel } from "@/state/appContext";
import { renderApp } from "@/test/render";

const { overview } = fixtures;
const zero = <T extends { value: number }>(num: T): T => ({ ...num, value: 0 });

/** What the API answers when no row matches: sums are 0, not empty (audit M5). */
const nothing: OverviewResponse = {
  ...overview,
  headline: {
    ...overview.headline,
    direction: "flat",
    change: zero(overview.headline.change),
    change_pct: null,
    top_drop: null,
  },
  kpis: overview.kpis.map((k) =>
    k.unit === "money" && k.base && k.comparison && k.change
      ? {
          ...k,
          base: zero(k.base),
          comparison: zero(k.comparison),
          change: zero(k.change),
          change_pct: null,
          sparkline: [],
        }
      : { ...k, base: null, comparison: null, change: null, change_pct: null, sparkline: [] },
  ),
  weekly: [],
  matrix: overview.matrix && {
    ...overview.matrix,
    points: [],
    x_threshold: null,
    y_threshold: null,
  },
  notices: [{ code: "no_data", message: "No rows match the periods and filters.", context: {} }],
};

describe("overview page", () => {
  it("says that nothing matches instead of reporting no change", async () => {
    mockApi({ "/overview": () => nothing });
    renderApp("/");
    expect(await screen.findByText("No data in this selection")).toBeInTheDocument();
    expect(screen.queryByText(/did not change/)).toBeNull();
    expect(screen.queryByRole("region", { name: "Summary" })).toBeNull();
  });

  it("still reports a selection that fell to zero", async () => {
    mockApi({ "/overview": () => ({ ...nothing, notices: [] }) });
    renderApp("/");
    expect(await screen.findByRole("region", { name: "Summary" })).toBeInTheDocument();
    expect(screen.queryByText("No data in this selection")).toBeNull();
  });

  // The link used to filter to the segment, where a mix effect is 0 by definition (audit M2).
  it("opens the drop inside the whole tree, where its effects are the ones of the headline", async () => {
    const row = [...fixtures.decomposition.segments].sort(
      (a, b) => a.change.value - b.change.value,
    )[0];
    const [factor = "", effect] =
      Object.entries(row?.effects ?? {}).sort(([, a], [, b]) => a.value - b.value)[0] ?? [];
    if (!row || !effect) throw new Error("fixture without segments");
    const top_drop = {
      segment: row.key,
      change: row.change,
      factor,
      factor_label: fixtures.meta.factors.find((f) => f.id === factor)?.label ?? factor,
      factor_effect: effect,
      filters: Object.fromEntries(Object.entries(row.key).map(([dim, value]) => [dim, [value]])),
    };
    mockApi({
      "/overview": () => ({ ...overview, headline: { ...overview.headline, top_drop } }),
    });
    const user = userEvent.setup();
    const { router } = renderApp("/");
    await user.click(await screen.findByRole("link", { name: /^Jump to Top Drop/ }));

    const params = new URLSearchParams(router.state.location.search);
    expect(router.state.location.pathname).toBe("/tree");
    expect(params.get("filters")).toBeNull();
    const marked = await screen.findByRole("row", { current: true });
    for (const [dim, value] of Object.entries(row.key)) {
      expect(marked).toHaveTextContent(valueLabel(fixtures.meta, dim, value));
    }
    // The matcher reads a no-break space as a space.
    const text = changeByUnit(effect.value, "money", { digits: 0 }).replace(/\s/gu, " ");
    expect(marked).toHaveTextContent(text);
  });
});
