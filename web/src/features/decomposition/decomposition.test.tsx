import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { DecompositionResponse } from "@/api/types";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { rowsAt } from "./BreakdownTable";
import { layoutTree, treeHeight } from "./treeLayout";
import { isExact, labelGoesRight, residualText, waterfallBars, waterfallOption } from "./waterfall";

const { decomposition: d, decompositionSum: sum, meta } = fixtures;

describe("waterfall", () => {
  it.each([
    ["product metric", d],
    ["sum metric", sum],
  ])("bars run from P0 to P1 without a gap: %s", (_name, data) => {
    const bars = waterfallBars(data);
    expect(bars[0]?.to).toBe(data.base_value.value);
    for (let i = 1; i < bars.length - 1; i++) expect(bars[i]?.from).toBe(bars[i - 1]?.to);
    const scale = Math.abs(data.base_value.value) + Math.abs(data.comparison_value.value);
    expect(Math.abs((bars.at(-2)?.to ?? 0) - data.comparison_value.value) / scale).toBeLessThan(
      1e-9,
    );
  });

  it("draws an entry/exit term only when there is one", () => {
    const at = d.steps.findIndex((s) => s.kind === "entry_exit");
    const step = d.steps[at];
    if (!step) throw new Error("fixture without an entry/exit step");
    expect(waterfallBars(d).some((b) => b.id === step.id)).toBe(false);
    const steps = d.steps.with(at, { ...step, value: { ...step.value, value: 10 } });
    expect(waterfallBars({ ...d, steps }).some((b) => b.id === step.id)).toBe(true);
  });

  it("moves a label that would leave the chart to the other side", () => {
    const chart = { left: 128, width: 460 };
    const label = "▲ +313.6K ₴";
    const goes = (left: number, right: number, grows: boolean) =>
      labelGoesRight(label, { left, right, grows }, chart);
    expect(goes(200, 220, true)).toBe(true);
    expect(goes(390, 400, true)).toBe(false);
    expect(goes(300, 320, false)).toBe(false);
    expect(goes(140, 160, false)).toBe(true);
  });

  it("states a residual that is not zero", () => {
    expect(residualText(d)).toBe("0.00\u00a0₴");
    expect(isExact(d)).toBe(true);
    const off: DecompositionResponse = {
      ...d,
      relative_residual: { ...d.relative_residual, value: -1e-3 },
    };
    expect(isExact(off)).toBe(false);
  });

  it("answers how much, where from and how sure in the tooltip", () => {
    const option = waterfallOption(d, { tone: () => "neutral" });
    const tooltip = Array.isArray(option.tooltip) ? option.tooltip[0] : option.tooltip;
    const format = tooltip?.formatter as (p: { dataIndex: number }) => string;
    const html = format({ dataIndex: 1 });
    const step = d.steps[0];
    expect(html).toContain(step?.label);
    expect(html).toContain("Share of the change");
    expect(html).toContain(step?.formula);
    expect(html).toContain("residual 0.00");
  });
});

describe("tree layout", () => {
  it("keeps siblings apart and centres parents", () => {
    const placed = layoutTree(sum.tree);
    expect(placed).toHaveLength(sum.tree.length);
    const leaves = placed.filter((p) => p.leaf).map((p) => p.y);
    expect(new Set(leaves).size).toBe(leaves.length);
    const root = placed.find((p) => p.value.parent === null);
    expect(root?.x).toBe(0);
    expect(root?.y).toBeGreaterThan(Math.min(...leaves));
    expect(root?.y).toBeLessThan(treeHeight(placed));
  });
});

describe("drill-down", () => {
  const [root = "", next = ""] = meta.segment_by;

  it("adds up from level to level", () => {
    const rows = rowsAt(d, root, []);
    expect(rows.length).toBeGreaterThan(1);
    for (const row of rows) {
      const inside = rowsAt(d, root, [[root, row.key[root] ?? ""]]);
      const total = inside.reduce((t, r) => t + r.change.value, 0);
      expect(total).toBeCloseTo(row.change.value, 2);
    }
  });

  it("follows the dimensions of the schema and can start from any of them", () => {
    const value = d.segments[0]?.key[next] ?? "";
    const rows = rowsAt(d, next, [[next, value]]);
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((r) => r.key[next] === value)).toBe(true);
  });
});

describe("KPI Tree page", () => {
  it("starts the drill-down over when the filter changes", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/tree");
    const dim = meta.dimensions.find((x) => x.id === meta.segment_by[0]);
    const value = d.by_dimension.find((b) => b.dimension === dim?.id)?.rows[0]?.value ?? "";
    await user.click(await screen.findByRole("button", { name: value }));
    const path = () => within(screen.getByRole("navigation", { name: "Drill-down" }));
    expect(path().getByText(value)).toBeInTheDocument();
    const filters = encodeURIComponent(JSON.stringify({ [dim?.id ?? ""]: [dim?.values[1]] }));
    await act(() => router.navigate(`/tree?filters=${filters}`));
    await waitFor(() => {
      expect(path().queryByText(value)).not.toBeInTheDocument();
    });
  });

  it("shows the residual, highlights a factor and drills down with breadcrumbs", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/tree");
    expect(await screen.findByTestId("residual")).toHaveTextContent("Residual: 0.00 ₴");

    const crumbs = await screen.findByRole("navigation", { name: "Drill-down" });
    const [first] = rowsAt(d, meta.segment_by[0] ?? "", []);
    const value = Object.values(first?.key ?? {})[0] ?? "";
    await user.click(screen.getByRole("button", { name: value }));
    await waitFor(() => {
      expect(
        within(screen.getByRole("navigation", { name: "Drill-down" })).getByText(value),
      ).toHaveAttribute("aria-current", "location");
    });
    expect(crumbs).toBeDefined();
  });

  it("sends the zero mode of the link and of the switch", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    renderApp("/tree");
    const [, other] = meta.zero_modes;
    await user.click(await screen.findByRole("radio", { name: other?.label ?? "" }));
    await waitFor(() => {
      const modes = calls
        .filter((c) => c.url.pathname.endsWith("/decomposition"))
        .map((c) => c.url.searchParams.get("zero_mode"));
      expect(modes).toEqual([meta.zero_modes[0]?.id, other?.id]);
    });
  });
});
