import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { DecompositionResponse } from "@/api/types";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { segmentLabel } from "@/state/appContext";
import { rowsAt } from "./BreakdownTable";
import { canvasHeight, factorOf, layoutTree, pathTo, treeSize } from "./treeLayout";
import { labelGoesRight } from "@/components/chart/waterfall";
import { isExact, residualText, waterfallBars, waterfallOption } from "./waterfall";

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

  it("gives the effect, its share and the largest segments by name in the tooltip", () => {
    const option = waterfallOption(d, {
      tone: () => "neutral",
      segmentLabel: (key) => segmentLabel(meta, key),
    });
    const tooltip = Array.isArray(option.tooltip) ? option.tooltip[0] : option.tooltip;
    const format = tooltip?.formatter as (p: { dataIndex: number }) => string;
    const html = format({ dataIndex: 1 });
    const step = d.steps[0];
    expect(html).toContain(step?.label);
    expect(html).toContain("Share of the change");
    expect(html).toContain(segmentLabel(meta, step?.top_segments[0]?.segment ?? {}));
    // Formulas are in the drawer.
    expect(html).not.toContain(step?.formula);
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
    expect(root?.y).toBeLessThan(treeSize(placed).height);
  });

  it("lights the way from the root to every node of a factor", () => {
    const factor = sum.tree.map(factorOf).find((f) => f !== null) ?? "";
    const path = pathTo(sum.tree, factor);
    const root = sum.tree.find((n) => n.parent === null);
    expect(path.has(root?.id ?? "")).toBe(true);
    for (const node of sum.tree.filter((n) => factorOf(n) === factor)) {
      expect(path.has(node.id) && path.has(node.parent ?? "")).toBe(true);
    }
    expect(sum.tree.some((n) => factorOf(n) !== null && !path.has(n.id))).toBe(true);
    expect(pathTo(sum.tree, null).size).toBe(0);
  });

  it("grows with the canvas and never gets lower than a readable minimum", () => {
    const size = treeSize(layoutTree(sum.tree));
    expect(canvasHeight(size, 2000)).toBeGreaterThan(canvasHeight(size, 500));
    expect(canvasHeight({ width: 300, height: 80 }, 1000)).toBe(300);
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

  it("switches the zero mode there and back, by click and by arrow key", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/tree");
    const [standard, other] = meta.zero_modes;
    const option = (label = "") => screen.findByRole("radio", { name: label });
    const search = () => new URLSearchParams(router.state.location.search).get("zero_mode");

    for (let round = 0; round < 2; round++) {
      await user.click(await option(other?.label));
      await waitFor(async () => {
        expect(await option(other?.label)).toBeChecked();
      });
      expect(search()).toBe(other?.id);
      await user.click(await option(standard?.label));
      await waitFor(async () => {
        expect(await option(standard?.label)).toBeChecked();
      });
      // The standard mode is the absence of the parameter: the link is back to what it was.
      expect(search()).toBeNull();
    }
    (await option(standard?.label)).focus();
    await user.keyboard("{ArrowRight}");
    await waitFor(async () => {
      expect(await option(other?.label)).toBeChecked();
    });
    const modes = calls
      .filter((c) => c.url.pathname.endsWith("/decomposition"))
      .map((c) => c.url.searchParams.get("zero_mode"));
    // Answers are cached: going back asks for nothing new.
    expect(modes).toEqual([standard?.id, other?.id]);
  });

  it("keeps the switch when the picked mode fails", async () => {
    const [standard, other] = meta.zero_modes;
    mockApi({
      "/decomposition": ({ url }) =>
        url.searchParams.get("zero_mode") === other?.id
          ? new Response(JSON.stringify({ code: "x", message: "Broken mode.", trace_id: "t" }), {
              status: 500,
            })
          : d,
    });
    const user = userEvent.setup();
    renderApp(`/tree?zero_mode=${other?.id ?? ""}`);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: standard?.label ?? "" }));
    expect(await screen.findByTestId("residual")).toBeInTheDocument();
  });
});
