import { screen } from "@testing-library/react";
import type { OverviewResponse } from "@/api/types";
import { fixtures, mockApi } from "@/test/api";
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
});
