import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { echarts } from "@/components/chart/echarts";
import type { SimulateRequest, SurfaceRequest, SurfaceResponse } from "@/api/types";
import { type Call, fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { contrast } from "../decomposition/concentration";
import {
  axisOptions,
  cellColor,
  cellOfEvent,
  cellTooltip,
  cellValue,
  defaultAxes,
  encodeAxis,
  HATCH,
  hatchOf,
  hatchSegments,
  identified,
  markerOf,
  parseAxis,
  reading,
  resolveAxes,
  summarize,
  surfaceOption,
  surfaceRequest,
  toIndex,
} from "./surface";
import { DEBOUNCE_MS } from "./useLeverDraft";

const { meta, simulate, surface } = fixtures;
const levers = meta.whatif?.levers ?? [];
const options = axisOptions(meta, {});
const rgb = (text: string) => (text.match(/\d+/g) ?? []).map(Number);

const surfaceCalls = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/surface"));
const bodyOf = (call: Call | undefined) => JSON.parse(call?.init?.body as string) as SurfaceRequest;
const params = (router: { state: { location: { search: string } } }) =>
  new URLSearchParams(router.state.location.search);

/** Expected default, from the fixture alone: the first rate group whose interval leaves out 0. */
const price = levers.find((l) => l.kind === "price");
const capacity = levers.find((l) => l.kind === "capacity");
const groups = meta.dimensions.find((d) => d.id === price?.by)?.values ?? [];
const measured = groups.find((g) =>
  simulate.elasticity.some((e) => e.group === g && (e.ci95_low.value > 0 || e.ci95_high.value < 0)),
);

describe("axes", () => {
  it("start with a rate on a measured group against the first capacity value", () => {
    expect(price && capacity && measured).toBeTruthy();
    const [x, y] = defaultAxes(options, simulate.elasticity) ?? [];
    expect(x).toMatchObject({ lever: price?.id, key: measured });
    expect(y).toMatchObject({
      lever: capacity?.id,
      key: meta.dimensions.find((d) => d.id === capacity?.by)?.values[0],
    });
    // The recorded answer has at least one group that is not measured, and it is not the default.
    expect(simulate.elasticity.some((e) => !identified(e))).toBe(true);
  });

  it("fall back to the first group when no interval leaves out 0", () => {
    const unmeasured = simulate.elasticity.map((e) => ({
      ...e,
      ci95_low: { ...e.ci95_low, value: -1 },
      ci95_high: { ...e.ci95_high, value: 1 },
    }));
    const [x] = defaultAxes(options, unmeasured) ?? [];
    expect(x?.key).toBe(groups[0]);
  });

  it("take the first two different levers when the profile lacks a kind", () => {
    const only = (kind: string) => options.filter((o) => o.kind !== kind);
    const noCapacity = defaultAxes(only("capacity"), simulate.elasticity) ?? [];
    expect(noCapacity[0]?.kind).toBe("price");
    expect(noCapacity[1]?.lever).not.toBe(noCapacity[0]?.lever);
    const noPrice = defaultAxes(only("price"), simulate.elasticity) ?? [];
    expect(noPrice[1]?.kind).toBe("capacity");
    expect(noPrice[0]?.lever).not.toBe(noPrice[1]?.lever);
    const neither = defaultAxes(
      options.filter((o) => o.kind !== "price" && o.kind !== "capacity"),
      simulate.elasticity,
    );
    expect(neither?.[0]?.lever).not.toBe(neither?.[1]?.lever);
    expect(
      defaultAxes(
        options.slice(0, 1).filter((o) => o.key === "*"),
        [],
      ),
    ).toBeNull();
  });

  it("use a link that names two different axes, and the default otherwise", () => {
    const [a, b] = [options[1], options[3]];
    if (!a || !b) throw new Error("fixture without enough lever values");
    const fallback = defaultAxes(options, simulate.elasticity);
    const resolve = (x: string, y: string) =>
      resolveAxes(options, x, y, simulate.elasticity)?.map(encodeAxis);
    expect(resolve(encodeAxis(a), encodeAxis(b))).toEqual([encodeAxis(a), encodeAxis(b)]);
    expect(resolve(encodeAxis(a), encodeAxis(a))).toEqual(fallback?.map(encodeAxis));
    expect(resolve("nothing:here", encodeAxis(b))).toEqual(fallback?.map(encodeAxis));
    expect(parseAxis("a:b:c")).toEqual({ lever: "a", key: "b:c" });
    expect(parseAxis("a")).toBeNull();
  });

  it("use `*` for a lever without a dimension", () => {
    const flat = levers.find((l) => l.by === null);
    expect(options.filter((o) => o.lever === flat?.id).map((o) => o.key)).toEqual(["*"]);
  });
});

describe("request", () => {
  const [x, y] = [surface.x, surface.y];
  const request: SimulateRequest = {
    filters: { [x.dimension ?? ""]: ["a"] },
    levers: {
      [x.lever]: { [x.key]: 0.1, other: 0.2 },
      [y.lever]: { [y.key]: -0.1 },
      third: { k: 0.05 },
    },
    use_elasticity: false,
  };

  it("leaves out the two lever values that the axes override, and empty levers", () => {
    const body = surfaceRequest(request, x, y);
    expect(body.levers).toEqual({ [x.lever]: { other: 0.2 }, third: { k: 0.05 } });
    expect(body).toMatchObject({ use_elasticity: false, filters: request.filters, size: 15 });
    expect(body.x).toEqual({ lever: x.lever, key: x.key });
  });

  it("does not change when only an axis lever moves", () => {
    const moved = {
      ...request,
      levers: { ...request.levers, [x.lever]: { [x.key]: 0.3, other: 0.2 } },
    };
    expect(surfaceRequest(moved, x, y)).toEqual(surfaceRequest(request, x, y));
  });
});

describe("position on the axis", () => {
  it("follows the uneven steps, and is the index at a point", () => {
    const values = [-0.3, -0.1, 0, 0.3];
    expect(toIndex(values, -0.3)).toBe(0);
    expect(toIndex(values, 0)).toBe(2);
    expect(toIndex(values, -0.2)).toBeCloseTo(0.5);
    expect(toIndex(values, -0.05)).toBeCloseTo(1.5);
    expect(toIndex(values, 0.15)).toBeCloseTo(2.5);
    expect(toIndex(values, 9)).toBe(3);
    expect(toIndex(values, -9)).toBe(0);
  });

  it("puts the sliders on the grid, or nowhere outside it", () => {
    const [ix, iy] = [4, 9];
    const levers = {
      [surface.x.lever]: { [surface.x.key]: surface.x.values[ix]?.value ?? 0 },
      [surface.y.lever]: { [surface.y.key]: surface.y.values[iy]?.value ?? 0 },
    };
    expect(markerOf(surface, levers)).toEqual({ ix, iy });
    expect(markerOf(surface, {})).toEqual({
      ix: toIndex(
        surface.x.values.map((v) => v.value),
        0,
      ),
      iy: toIndex(
        surface.y.values.map((v) => v.value),
        0,
      ),
    });
    expect(markerOf(surface, { [surface.x.lever]: { [surface.x.key]: 5 } })).toBeNull();
  });
});

describe("colours and patterns", () => {
  it("are green for a gain, red for a loss, neutral at zero, and symmetric", () => {
    const [neutral, gain, loss] = [cellColor(0, 10), cellColor(6, 10), cellColor(-6, 10)].map(rgb);
    expect(neutral).toEqual(rgb(cellColor(null, 10)));
    const [g, r] = [gain ?? [], loss ?? []];
    expect(g[1]).toBeGreaterThan(g[0] ?? 0); // green leads
    expect(r[0]).toBeGreaterThan(r[1] ?? 0); // red leads
    // The same size in the other direction is the same distance from neutral.
    const far = (c: number[]) =>
      (neutral ?? []).reduce((s, n, i) => s + Math.abs(n - (c[i] ?? 0)), 0);
    expect(far(g)).toBeGreaterThan(0);
    expect(Math.abs(far(g) - far(r))).toBeLessThan(far(g) * 0.5);
    // Depth follows the size, on one scale for both signs.
    expect(far(rgb(cellColor(9, 10)))).toBeGreaterThan(far(g));
    expect(far(rgb(cellColor(-9, 10)))).toBeGreaterThan(far(r));
    expect(far(rgb(cellColor(0.001, 10)))).toBeGreaterThan(0);
  });

  it("keeps the hatching at 3:1 or better on every fill", () => {
    const hex = (c: string) =>
      `#${rgb(c)
        .map((x) => x.toString(16).padStart(2, "0"))
        .join("")}`;
    for (const share of [-1, -0.75, -0.5, -0.25, -0.01, 0, 0.01, 0.25, 0.5, 0.75, 1]) {
      expect(contrast(HATCH, hex(cellColor(share * 10, 10)))).toBeGreaterThanOrEqual(3);
    }
  });

  it("hatch every cell that is not in the observed range, in two patterns", () => {
    expect(hatchOf("in_observed_range")).toBe("none");
    expect(hatchOf("unidentified_elasticity")).toBe("cross");
    expect(hatchOf("extrapolated")).toBe("diagonal");
    expect(hatchOf("reaction_ignored")).toBe("diagonal");
    expect(hatchSegments(40, 28, "none")).toEqual([]);
    const [diagonal, cross] = [hatchSegments(40, 28, "diagonal"), hatchSegments(40, 28, "cross")];
    expect(diagonal.length).toBeGreaterThan(3);
    expect(cross.length).toBeGreaterThan(diagonal.length);
    for (const [x0, y0, x1, y1] of cross) {
      for (const [x, y] of [
        [x0, y0],
        [x1, y1],
      ] as const) {
        expect(x).toBeGreaterThanOrEqual(-1e-9);
        expect(x).toBeLessThanOrEqual(40 + 1e-9);
        expect(y).toBeGreaterThanOrEqual(-1e-9);
        expect(y).toBeLessThanOrEqual(28 + 1e-9);
      }
    }
  });
});

/** Runs the second series of the option on a plain grid of 10 px steps. */
function overlay(view: Parameters<typeof surfaceOption>[0]) {
  const series = surfaceOption(view).series;
  const second = Array.isArray(series) ? series[1] : null;
  const render = second && "renderItem" in second ? second.renderItem : null;
  const api = {
    coord: ([i = 0, j = 0]: number[]) => [100 + i * 10, 300 - j * 10],
    size: () => [10, 10],
  };
  const group = render?.({ dataIndex: 0 } as never, api as never) as {
    children: { type: string; shape: Record<string, unknown>; style: Record<string, unknown> }[];
  } | null;
  return group?.children ?? [];
}

const names = {
  x: "X",
  y: "Y",
  outcome: { revenue: "Revenue", profit: "Profit" },
};

describe("option", () => {
  it("draws the break-even line at lever values, also over the uneven step", () => {
    const base = structuredClone(surface);
    base.x.values = [-0.3, -0.1, 0, 0.3].map((value, i) => ({ value, explain_key: `x${i}` }));
    base.y.values = [-0.2, 0, 0.1, 0.5].map((value, i) => ({ value, explain_key: `y${i}` }));
    const num = (value: number) => ({ value, explain_key: "n" });
    // From (-0.2, -0.1) halfway to the first and the second step, to (0.15, 0.3) on the last two.
    base.contours = [
      { output: "profit", lines: [{ x0: num(-0.2), y0: num(-0.1), x1: num(0.15), y1: num(0.3) }] },
    ];
    const children = overlay({ surface: base, outcome: "profit", names, marker: null });
    const lines = children.filter((c) => c.type === "line");
    // A white edge and the dashed line over it.
    expect(lines).toHaveLength(2);
    expect(lines[1]?.style["lineDash"]).toBeTruthy();
    const shape = lines[1]?.shape ?? {};
    // x: 0.5 and 2.5 steps; y: 0.5 and 2.5 steps (up is smaller in pixels).
    expect(shape).toMatchObject({ x1: 100 + 5, x2: 100 + 25, y1: 300 - 5, y2: 300 - 25 });
  });

  it("draws the line of the outcome that is shown, and a marker only on the grid", () => {
    const view = { surface, outcome: "revenue" as const, names, marker: null };
    const revenue = surface.contours.find((c) => c.output === "revenue");
    expect(overlay(view).filter((c) => c.type === "line")).toHaveLength(
      (revenue?.lines.length ?? 0) * 2,
    );
    expect(overlay(view).some((c) => c.type === "polygon")).toBe(false);
    expect(overlay({ ...view, marker: { ix: 7, iy: 5 } }).some((c) => c.type === "polygon")).toBe(
      true,
    );
  });

  it("carries one item per cell, with its position", () => {
    const option = surfaceOption({ surface, outcome: "profit", names, marker: null });
    const series = Array.isArray(option.series) ? option.series[0] : null;
    const data = (series && "data" in series ? series.data : []) as { ix: number; iy: number }[];
    expect(data).toHaveLength(surface.cells.length);
    expect(data.map((d) => [d.ix, d.iy])).toEqual(surface.cells.map((c) => [c.ix, c.iy]));
    expect(cellOfEvent({ data: data[3] })).toEqual({ ix: data[3]?.ix, iy: data[3]?.iy });
    expect(cellOfEvent({ data: null })).toBeNull();
  });
});

describe("tooltip", () => {
  const html = (index: number, outcome: "revenue" | "profit" = "profit") =>
    new DOMParser().parseFromString(
      cellTooltip({ surface, outcome, names, marker: null }, index),
      "text/html",
    );

  it("has a heading and two to five aligned figures, with the sign and the reading in words", () => {
    for (const index of surface.cells.keys()) {
      const doc = html(index);
      expect(doc.querySelector("p")?.textContent).toMatch(/^X /);
      const rows = doc.querySelectorAll("dt");
      expect(rows.length).toBeGreaterThanOrEqual(2);
      expect(rows.length).toBeLessThanOrEqual(5);
      const cell = surface.cells[index];
      const shown = doc.querySelector("dd")?.textContent ?? "";
      const value = cell ? (cellValue(cell, "profit") ?? 0) : 0;
      expect(shown).toContain(value < 0 ? "▼" : value > 0 ? "▲" : "•");
      expect(doc.body.textContent).toContain(cell ? reading(cell, "Profit") : "?");
    }
  });

  it("says why a cell is not counted", () => {
    const hatched = surface.cells.findIndex((c) => c.reliability !== "in_observed_range");
    expect(html(hatched).body.textContent).toContain("Not counted");
    const safe = surface.cells.findIndex((c) => c.safe);
    expect(html(safe).body.textContent).toContain("No loss in");
    expect(html(-1).body.textContent).toBe("");
  });

  it("names the output that safety refers to when the map shows the other one", () => {
    for (const [index, cell] of surface.cells.entries()) {
      const text = html(index, "revenue").body.textContent;
      if (cell.reliability !== "in_observed_range") expect(text).toContain("Not counted");
      else
        expect(text).toContain(
          cell.safe
            ? "No loss in Profit at the point estimate"
            : "Loss in Profit at the point estimate",
        );
    }
  });

  it("gives only revenue where the profile has no costs", () => {
    const noCosts = { ...surface, cells: surface.cells.map((c) => ({ ...c, profit: null })) };
    const text = cellTooltip({ surface: noCosts, outcome: "revenue", names, marker: null }, 0);
    expect(text).toContain("Revenue");
    expect(text).not.toContain("Profit");
  });
});

describe("summary", () => {
  it("counts safe cells, and the cells that are hatched but look fine", () => {
    const s = summarize(surface);
    expect(s.safe).toBe(surface.cells.filter((c) => c.safe).length);
    expect(s.total).toBe(surface.cells.length);
    expect(s.unclaimed).toBe(
      surface.cells.filter((c) => c.reliability !== "in_observed_range").length,
    );
    expect(s.looksFine).toBe(
      surface.cells.filter(
        (c) => c.reliability !== "in_observed_range" && (c.profit?.value ?? 0) >= 0,
      ).length,
    );
  });
});

/** The page with the recorded surface; the table is open and sorted as it comes. */
async function openPanel(link = "/what-if", overrides: Record<string, (c: Call) => unknown> = {}) {
  const calls = mockApi(overrides);
  const view = renderApp(link);
  const heading = await screen.findByRole("heading", { name: "Safe Operating Zone" });
  const panel = within(heading.closest(".panel") as HTMLElement);
  return { calls, panel, ...view };
}

describe("panel", () => {
  it("asks for the default axes without the levers that they override", async () => {
    const [x, y] = defaultAxes(options, simulate.elasticity) ?? [];
    const lever = JSON.stringify({ [x?.lever ?? ""]: { [x?.key ?? ""]: 0.05 } });
    const { calls, panel } = await openPanel(`/what-if?levers=${encodeURIComponent(lever)}`);
    await panel.findByText(/cells show no loss|No cell can be counted/);
    const [call] = surfaceCalls(calls);
    const body = bodyOf(call);
    expect(body.x).toEqual({ lever: x?.lever, key: x?.key });
    expect(body.y).toEqual({ lever: y?.lever, key: y?.key });
    expect(body.levers).toEqual({});
    expect(panel.getByText(/other levers of the scenario stay in force/)).toBeInTheDocument();
  });

  it("writes the choice of an axis into the link and swaps when both would be equal", async () => {
    const user = userEvent.setup();
    const { panel, router, calls } = await openPanel();
    await panel.findByText(/cells show no loss|No cell can be counted/);
    const [x, y] = defaultAxes(options, simulate.elasticity) ?? [];
    const target = options.find((o) => o.lever !== x?.lever && o.lever !== y?.lever);
    await user.click(panel.getByRole("combobox", { name: /^Horizontal/ }));
    await user.click(await screen.findByRole("option", { name: target?.label ?? "" }));
    await waitFor(() => {
      expect(params(router).get("map_x")).toBe(encodeAxis(target ?? { lever: "", key: "" }));
    });
    expect(params(router).get("map_y")).toBe(encodeAxis(y ?? { lever: "", key: "" }));
    await waitFor(() => {
      expect(surfaceCalls(calls)).toHaveLength(2);
    });
    // The vertical axis takes the horizontal axis' place when it is chosen for the horizontal.
    await user.click(panel.getByRole("combobox", { name: /^Horizontal/ }));
    await user.click(await screen.findByRole("option", { name: y?.label ?? "" }));
    await waitFor(() => {
      expect(params(router).get("map_x")).toBe(encodeAxis(y ?? { lever: "", key: "" }));
    });
    expect(params(router).get("map_y")).toBe(encodeAxis(target ?? { lever: "", key: "" }));
  });

  it("sets both sliders from the table, keeping the other levers and running the simulation", async () => {
    const user = userEvent.setup();
    const third = options.find((o) => o.lever !== surface.x.lever && o.lever !== surface.y.lever);
    const keep = { [third?.lever ?? ""]: { [third?.key ?? ""]: 0.07 } };
    // The recorded map is for its own axes, so the link asks for them: the request then equals
    // the answer, as it does against the real API.
    const axes = `map_x=${encodeURIComponent(encodeAxis(surface.x))}&map_y=${encodeURIComponent(encodeAxis(surface.y))}`;
    const { panel, router, calls } = await openPanel(
      `/what-if?${axes}&levers=${encodeURIComponent(JSON.stringify(keep))}`,
    );
    await user.click(await panel.findByRole("button", { name: /^Show as table/ }));
    const cell = surface.cells.find((c) => c.ix !== 7 && c.iy !== 5 && !c.safe) ?? surface.cells[0];
    if (!cell) throw new Error("fixture without cells");
    const [vx, vy] = [surface.x.values[cell.ix]?.value, surface.y.values[cell.iy]?.value];
    const buttons = panel.getAllByRole("button", { name: /^Set levers/ });
    expect(buttons).toHaveLength(surface.cells.length);
    const wanted = buttons[cell.iy * surface.x.values.length + cell.ix];
    await user.click(wanted as HTMLElement);
    await waitFor(() => {
      expect(JSON.parse(params(router).get("levers") ?? "{}")).toEqual({
        ...keep,
        [surface.x.lever]: { [surface.x.key]: vx },
        [surface.y.lever]: { [surface.y.key]: vy },
      });
    });
    expect(panel.getByText(/Monte Carlo runs for this point/)).toHaveAttribute("role", "status");
    // The standard debounced request carries the point, and the map is not asked again.
    await waitFor(() => {
      const sims = calls.filter((c) => c.url.pathname.endsWith("/simulate"));
      const last = JSON.parse(sims.at(-1)?.init?.body as string) as SimulateRequest;
      expect(last.levers?.[surface.x.lever]?.[surface.x.key]).toBe(vx);
    });
    expect(surfaceCalls(calls)).toHaveLength(1);
  });

  it("sets the levers from a click on a cell of the chart", async () => {
    const axes = `map_x=${encodeURIComponent(encodeAxis(surface.x))}&map_y=${encodeURIComponent(encodeAxis(surface.y))}`;
    const { panel, router } = await openPanel(`/what-if?${axes}`);
    await panel.findByText(/cells show no loss|No cell can be counted/);
    const host = document.querySelector<HTMLElement>("[data-chart][aria-label^='Change in']");
    const chart = host ? echarts.getInstanceByDom(host) : null;
    expect(chart).toBeTruthy();
    const cell = surface.cells[40];
    // The chart has no layout in jsdom, so the click is raised the way ECharts raises it.
    act(() => {
      (chart as unknown as { trigger: (n: string, e: unknown) => void }).trigger("click", {
        seriesIndex: 0,
        data: { ix: cell?.ix, iy: cell?.iy },
      });
    });
    await waitFor(() => {
      const set = JSON.parse(params(router).get("levers") ?? "{}") as Record<
        string,
        Record<string, number>
      >;
      expect(set[surface.x.lever]?.[surface.x.key]).toBe(
        surface.x.values[cell?.ix ?? 0]?.value ?? 0,
      );
    });
  });

  it("explains in words why no cell is counted, and claims nothing to be safe", async () => {
    const none: SurfaceResponse = {
      ...surface,
      cells: surface.cells.map((c) => ({ ...c, safe: false })),
    };
    const { panel } = await openPanel("/what-if", { "/whatif/surface": () => none });
    expect(await panel.findByText(/No cell can be counted as free of a loss/)).toBeInTheDocument();
    expect(panel.getByText(/are hatched, so they are not counted/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/optimal|best|recommended|is safe|are safe/i);
  });

  it("says next to the count what history does not check", async () => {
    const { panel } = await openPanel();
    const count = await panel.findByText(/cells show no loss|No cell can be counted/);
    const unchecked = surface.notices.find((n) => n.code === "no_observed_range");
    expect(unchecked).toBeDefined();
    expect(count).toHaveTextContent(unchecked?.message ?? "?");
    expect(count).not.toHaveTextContent(/inside the observed data/);
  });

  it("names the groups whose reaction is not measured", async () => {
    const group = surface.x.values.length > 0 ? (groups[0] ?? "x") : "x";
    const unidentified: SurfaceResponse = { ...surface, unidentified_groups: [group] };
    const { panel } = await openPanel("/what-if", { "/whatif/surface": () => unidentified });
    expect(await panel.findByText(/do not show how demand of/)).toHaveTextContent(
      /cells that change their price are not counted/,
    );
  });

  it("keeps the old map on screen, marked as updating, while the next one loads", async () => {
    const user = userEvent.setup();
    let calls = 0;
    const { panel } = await openPanel("/what-if", {
      "/whatif/surface": () => {
        calls += 1;
        return calls === 1 ? surface : new Promise(() => undefined);
      },
    });
    await panel.findByText(/cells show no loss|No cell can be counted/);
    const [x] = defaultAxes(options, simulate.elasticity) ?? [];
    const other = options.find((o) => o.lever !== x?.lever && o.kind !== "capacity");
    await user.click(panel.getByRole("combobox", { name: /^Horizontal/ }));
    await user.click(await screen.findByRole("option", { name: other?.label ?? "" }));
    await act(() => new Promise((r) => setTimeout(r, DEBOUNCE_MS)));
    expect(await panel.findByText("Updating…")).toBeInTheDocument();
    expect(panel.getByText(/cells show no loss|No cell can be counted/)).toBeInTheDocument();
  });

  it("shows an error and a retry when the map cannot be computed", async () => {
    const { panel } = await openPanel("/what-if", {
      "/whatif/surface": () =>
        new Response(
          JSON.stringify({ code: "same_axis", message: "The axes must differ.", trace_id: "t-1" }),
          {
            status: 422,
          },
        ),
    });
    expect(await panel.findByRole("alert")).toHaveTextContent(/axes must differ/);
    expect(panel.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
