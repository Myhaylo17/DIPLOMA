import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type {
  ConcentrationNode,
  ConcentrationResponse,
  ConcentrationScope,
  MetaSchema,
} from "@/api/types";
import { echarts } from "@/components/chart/echarts";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import { dimensionLabel, metricDirection, segmentLabel, valueLabel } from "@/state/appContext";
import { encodeFilters, parseFilters } from "@/state/urlState";
import { type Call, fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import {
  buildTiles,
  contrast,
  dimensionOrders,
  effectTone,
  encodeFocus,
  findFocus,
  indexTiles,
  isExact,
  mix,
  nodeRows,
  parseDims,
  shownTiles,
  tileColors,
  tilePath,
  type Tile,
  tileTooltip,
  treemapOption,
  VERDICTS,
  visibleTiles,
  withPath,
} from "./concentration";

const { concentration: data, meta } = fixtures;
const withValue = (of: typeof data.change, value: number) => ({ ...of, value });

const calls = (all: Call[]) =>
  all.filter((c) => c.url.pathname.endsWith("/decomposition/concentration"));
const params = (router: { state: { location: { search: string } } }) =>
  new URLSearchParams(router.state.location.search);

/** The recorded answer with one scope changed. */
function withScope(id: string, patch: Partial<ConcentrationScope>): ConcentrationResponse {
  return {
    ...data,
    scopes: data.scopes.map((s) => (s.id === id ? { ...s, ...patch } : s)),
  };
}

/** What the backend answers for a scope where nothing moved beyond rounding. */
const FLAT: Partial<ConcentrationScope> = {
  hhi: null,
  hhi_floor: null,
  effective: null,
  top_share: null,
  top_size_share: null,
  excess: null,
  top: [],
};

/** Every leaf split in two by a third dimension, effect and size halved: three levels below a factor. */
function threeLevels(): { data: ConcentrationResponse; meta: MetaSchema } {
  const nodes: ConcentrationNode[] = [];
  for (const n of data.nodes) {
    nodes.push(n);
    if (n.level !== "dimension" || Object.keys(n.path).length !== 2) continue;
    for (const [j, value] of ["x", "y"].entries()) {
      const half = (x: typeof n.base) => ({ ...x, value: x.value / 2 });
      nodes.push({
        ...n,
        id: `${n.id}.${j}`,
        parent: n.id,
        label: `Third ${value}`,
        path: { ...n.path, third: value },
        base: half(n.base),
        comparison: half(n.comparison),
        effect: half(n.effect),
        share: n.share && half(n.share),
        size: half(n.size),
      });
    }
  }
  const dims = [...data.dims, "third"];
  const extra = meta.dimensions.find((d) => d.id === "branch");
  if (!extra) throw new Error("fixture without a branch dimension");
  return {
    data: { ...data, dims, nodes },
    meta: {
      ...meta,
      segment_by: dims,
      dimensions: [...meta.dimensions, { ...extra, id: "third", label: "Third" }],
    },
  };
}

/** The same answer for one dimension only: the branch level is dropped. */
function oneLevel(): { data: ConcentrationResponse; meta: MetaSchema } {
  return {
    data: {
      ...data,
      dims: ["class"],
      nodes: data.nodes.filter((n) => Object.keys(n.path).length <= 1),
      scopes: data.scopes.map((s) => ({
        ...s,
        top: s.top.map((t) => ({ ...t, key: { class: t.key["class"] ?? "" } })),
      })),
    },
    meta: { ...meta, segment_by: ["class"] },
  };
}

/** The first factor with segments below it; a shared factor has none. */
const splitFactor = (root: Tile | null | undefined) =>
  root?.children?.find((c) => c.children?.length);

const hexOf = (c: string) => /^#[0-9a-f]{6}$/.test(c);

describe("helpers", () => {
  it("lists every order of the dimensions, the profile's own first", () => {
    expect(dimensionOrders(["a"])).toEqual([["a"]]);
    expect(dimensionOrders(["a", "b"])).toEqual([
      ["a", "b"],
      ["b", "a"],
    ]);
    const three = dimensionOrders(["a", "b", "c"]);
    expect(three).toHaveLength(6);
    expect(three[0]).toEqual(["a", "b", "c"]);
    expect(new Set(three.map((o) => o.join(","))).size).toBe(6);
  });

  it("takes the order of a link only when it is a permutation of the profile's dimensions", () => {
    const own = ["a", "b", "c"];
    expect(parseDims("c,a,b", own)).toEqual(["c", "a", "b"]);
    for (const bad of [undefined, "", "a,b", "a,b,b", "a,b,z", "a,b,c,a"]) {
      expect(parseDims(bad, own)).toEqual(own);
    }
  });

  it("puts a segment on top of the filters of the page and replaces the same dimension", () => {
    expect(withPath(null, { class: "COMP" })).toEqual({ class: ["COMP"] });
    expect(withPath({ class: ["ECON", "COMP"], branch: ["BR01"] }, { class: "COMP" })).toEqual({
      class: ["COMP"],
      branch: ["BR01"],
    });
  });

  it("takes a float error of a rounding for no residual and a real one for a residual", () => {
    expect(isExact({ ...data, residual: { ...data.residual, value: 1e-10 } })).toBe(true);
    expect(isExact({ ...data, residual: { ...data.residual, value: 0.5 } })).toBe(false);
  });

  it("gives good and bad by the direction of the metric and none for a mix factor", () => {
    expect(metricDirection(meta, data.metric_id)).toBe("good-up");
    expect(effectTone(meta, data.metric_id, "price", 5)).toBe("positive");
    expect(effectTone(meta, data.metric_id, "price", -5)).toBe("negative");
    expect(effectTone(meta, data.metric_id, "price", 0)).toBe("neutral");
    expect(effectTone(meta, data.metric_id, "price", 1e-12, 1e-9)).toBe("neutral");
    expect(effectTone(meta, data.metric_id, "demand_mix", 5)).toBe("neutral");
    expect(effectTone(meta, data.metric_id, null, -5)).toBe("negative");
  });

  it("mixes colours and measures contrast the WCAG way", () => {
    expect(mix("#000000", "#ffffff", 0.5)).toBe("#808080");
    expect(mix("#102030", "#102030", 0.7)).toBe("#102030");
    expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrast("#777777", "#777777")).toBeCloseTo(1, 5);
  });

  it.each(["positive", "negative", "neutral"] as const)(
    "keeps the text of a %s tile readable at every depth",
    (tone) => {
      for (const effect of [-3, 3]) {
        for (const ratio of [0, 0.01, 0.25, 0.5, 1, 4]) {
          const { fill, text } = tileColors(tone, effect, ratio);
          expect(hexOf(fill) && hexOf(text)).toBe(true);
          expect(contrast(fill, text)).toBeGreaterThanOrEqual(4.5);
        }
      }
    },
  );

  it("draws an effect of exactly zero as an empty tile", () => {
    const { fill, text } = tileColors("positive", 0, 1);
    expect(contrast(fill, text)).toBeGreaterThanOrEqual(4.5);
    expect(fill).not.toBe(tileColors("positive", 1, 1).fill);
  });
});

describe("the hierarchy as tiles", () => {
  const root = buildTiles(data, meta);
  if (!root) throw new Error("fixture without a root");
  const index = indexTiles(root);

  it("has a tile for every node that has an area and none for the others", () => {
    const drawn = data.nodes.filter((n) => n.size.value > 0);
    expect(index.size).toBe(drawn.length);
    for (const n of drawn) expect(index.get(n.id)?.value).toBe(n.size.value);
    expect(root.id).toBe(data.nodes.find((n) => n.parent === null)?.id);
  });

  it("leaves out an entrant and keeps it in the table", () => {
    const [leaf] = data.nodes.filter((n) => n.level === "dimension" && n.path["branch"]);
    if (!leaf) throw new Error("fixture without a leaf");
    const entrants: ConcentrationResponse = {
      ...data,
      nodes: data.nodes.map((n) =>
        n.id === leaf.id ? { ...n, size: { ...n.size, value: 0 } } : n,
      ),
      not_drawn: { ...data.not_drawn, value: 1 },
    };
    const tiles = buildTiles(entrants, meta);
    expect(tiles && indexTiles(tiles).has(leaf.id)).toBe(false);
    expect(nodeRows(entrants)).toHaveLength(data.nodes.length);
    expect(nodeRows(entrants).find((r) => r.node.id === leaf.id)?.drawn).toBe(false);
  });

  it("returns nothing when the whole answer has no area", () => {
    const flat: ConcentrationResponse = {
      ...data,
      nodes: data.nodes.map((n) => ({ ...n, size: { ...n.size, value: 0 } })),
    };
    expect(buildTiles(flat, meta)).toBeNull();
  });

  it("carries sizes and effects of the children up to the parent, at every level", () => {
    for (const tile of index.values()) {
      if (!tile.children?.length) continue;
      // A factor repeats the totals, so the children of the total do not add up to it.
      if (tile.level === "total") continue;
      const size = tile.children.reduce((t, c) => t + c.value, 0);
      expect(Math.abs(size - tile.value)).toBeLessThan(1e-6 * Math.max(1, tile.value));
      const effect = tile.children.reduce((t, c) => t + c.effect, 0);
      expect(Math.abs(effect - tile.effect)).toBeLessThan(
        1e-6 * Math.max(1, Math.abs(tile.effect)),
      );
    }
  });

  it("orders segments by size, and keeps the factors in the order of the metric", () => {
    expect(root.children?.map((c) => c.factor)).toEqual(
      data.scopes.filter((s) => s.id !== "total").map((s) => s.id),
    );
    for (const tile of index.values()) {
      if (tile.level === "total") continue;
      const sizes = tile.children?.map((c) => c.value) ?? [];
      expect(sizes).toEqual([...sizes].sort((a, b) => b - a));
    }
  });

  it("names the way from the factor down to a tile and back up to the total", () => {
    const leaf = [...index.values()].find(
      (t) => t.level === "dimension" && t.children === undefined,
    );
    if (!leaf) throw new Error("fixture without a leaf tile");
    expect(leaf.trail).toHaveLength(3);
    expect(tilePath(index, leaf.id).map((t) => t.id)).toEqual([
      root.id,
      leaf.parent && index.get(leaf.parent)?.parent,
      leaf.parent,
      leaf.id,
    ]);
    expect(tilePath(index, "nonsense")).toEqual([]);
  });

  it("draws two levels below the tile in focus, whatever its depth", () => {
    const depth = (t: { children?: unknown[] }): number => {
      const kids = (t.children ?? []) as { children?: unknown[] }[];
      return kids.length === 0 ? 0 : 1 + Math.max(...kids.map(depth));
    };
    expect(shownTiles(root).every((t) => depth(t) <= 1)).toBe(true);
    const factor = splitFactor(root);
    if (!factor) throw new Error("fixture without a factor tile");
    expect(shownTiles(factor).every((t) => depth(t) <= 1)).toBe(true);
    expect(visibleTiles(factor).length).toBe(
      data.nodes.filter((n) => n.id.startsWith(`${factor.id}.`)).length,
    );
    expect(visibleTiles(root).length).toBeLessThan(index.size);
  });

  it("handles three levels of dimensions: the third shows only after a zoom", () => {
    const three = threeLevels();
    const tiles = buildTiles(three.data, three.meta);
    if (!tiles) throw new Error("no tiles");
    const all = indexTiles(tiles);
    const factor = splitFactor(tiles);
    const klass = factor?.children?.[0];
    const branch = klass?.children?.[0];
    expect(branch?.children).toHaveLength(2);
    // Effects of the halves add up to the leaf, sizes to the leaf's size.
    expect(branch?.children?.reduce((t, c) => t + c.effect, 0)).toBeCloseTo(
      branch?.effect ?? NaN,
      6,
    );
    expect(visibleTiles(tiles).some((t) => t.path["third"])).toBe(false);
    if (!klass) throw new Error("no tiles");
    expect(visibleTiles(klass).some((t) => t.path["third"])).toBe(true);
    expect(all.size).toBe(three.data.nodes.length);
    expect(tilePath(all, branch?.children?.[0]?.id ?? "")).toHaveLength(5);
  });
});

describe("tooltip", () => {
  const root = buildTiles(data, meta);
  if (!root) throw new Error("fixture without a root");

  it("has a heading and two to five aligned figures for every tile, none of them a formula", () => {
    for (const tile of indexTiles(root).values()) {
      const html = tooltipHtml(tileTooltip(tile, data));
      const rows = html.match(/<dd/g)?.length ?? 0;
      expect(rows).toBeGreaterThanOrEqual(2);
      expect(rows).toBeLessThanOrEqual(5);
      expect(html).toContain(tile.name);
      expect(html).not.toMatch(/SELECT|Σ|ln\(/);
    }
  });

  it("says that a share is not meaningful instead of showing zero", () => {
    const tile = indexTiles(root).get("total");
    if (!tile) throw new Error("no total");
    const html = tooltipHtml(tileTooltip({ ...tile, share: null }, data));
    expect(html).toContain("n/m");
  });

  it("reaches the chart through the formatter and shows the trail of a nested tile", () => {
    const option = treemapOption(root, data, meta);
    const tooltip = Array.isArray(option.tooltip) ? option.tooltip[0] : option.tooltip;
    const format = tooltip?.formatter as unknown as (p: { data: unknown }) => string;
    const leaf = [...indexTiles(root).values()].find((t) => t.trail.length === 2);
    if (!leaf) throw new Error("no nested tile");
    const html = format({ data: leaf });
    expect(html).toContain(leaf.name);
    expect(html).toContain(leaf.trail[0]);
    expect(format({ data: undefined })).toBe("");
  });

  it("gives a rise and a fall a sign besides colour", () => {
    const base = indexTiles(root).get("total");
    if (!base) throw new Error("no total");
    expect(tooltipHtml(tileTooltip({ ...base, effect: 10, tone: "positive" }, data))).toMatch(/\+/);
    expect(tooltipHtml(tileTooltip({ ...base, effect: -10, tone: "negative" }, data))).toMatch(
      /[−-]/,
    );
  });
});

/** The panel that holds a heading. */
const panel = (name: string) => {
  const section = screen.getByRole("heading", { name }).closest("section");
  if (!section) throw new Error(`no panel ${name}`);
  return within(section);
};

async function open(
  url = "/tree?view=concentration",
  overrides: Parameters<typeof mockApi>[0] = {},
) {
  const api = mockApi(overrides);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const view = renderApp(url);
  await screen.findByRole("heading", { name: "Concentration of the change" });
  return { api, user, ...view };
}

describe("the switch and the link", () => {
  it("is reached from the page's switch, keeps the view in the link and asks with the profile's order", async () => {
    const api = mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/tree");
    await user.click(await screen.findByRole("radio", { name: "Concentration" }));
    await screen.findByRole("heading", { name: "Concentration of the change" });
    expect(params(router).get("view")).toBe("concentration");
    await waitFor(() => {
      expect(calls(api).at(-1)?.url.searchParams.getAll("dims")).toEqual(meta.segment_by);
    });
    await user.click(screen.getByRole("radio", { name: "Two periods" }));
    expect(params(router).get("view")).toBeNull();
  });

  it("reads the order and the zero treatment from the link and writes them back", async () => {
    const order = [...meta.segment_by].reverse();
    const other = meta.zero_modes[1]?.id ?? "";
    const { api, user, router } = await open(
      `/tree?view=concentration&conc_dims=${order.join(",")}&zero_mode=${other}`,
    );
    await waitFor(() => {
      const last = calls(api).at(-1)?.url.searchParams;
      expect(last?.getAll("dims")).toEqual(order);
      expect(last?.get("zero_mode")).toBe(other);
    });
    // Choosing the profile's own order leaves the link without a parameter.
    const label = (o: string[]) => o.map((d) => dimensionLabel(meta, d)).join(" › ");
    await choose(user, "Order of the dimensions", label(meta.segment_by));
    expect(params(router).get("conc_dims")).toBeNull();
    await waitFor(() => {
      expect(calls(api).at(-1)?.url.searchParams.getAll("dims")).toEqual(meta.segment_by);
    });
    await choose(user, "Order of the dimensions", label(order));
    expect(params(router).get("conc_dims")).toBe(order.join(","));
  });

  it("ignores an order in the link that is not a permutation", async () => {
    const { api } = await open("/tree?view=concentration&conc_dims=nonsense,branch");
    await waitFor(() => {
      expect(calls(api).at(-1)?.url.searchParams.getAll("dims")).toEqual(meta.segment_by);
    });
  });
});

describe("the verdict", () => {
  it.each(["localized", "systemic", "no_change", "too_few_segments", "shared_factor"] as const)(
    "shows %s with its name, its meaning and no figures it does not have",
    async (verdict) => {
      const flat = verdict !== "localized" && verdict !== "systemic";
      mockApi({
        "/decomposition/concentration": () =>
          withScope("total", {
            ...(flat ? FLAT : {}),
            ...(verdict === "too_few_segments" ? { top_count: withValue(data.segments, 1) } : {}),
            verdict,
          }),
      });
      renderApp("/tree?view=concentration");
      await screen.findByRole("heading", { name: "Concentration of the change" });
      const headline = panel("Concentration of the change");
      expect(headline.getAllByText(VERDICTS[verdict].label).length).toBeGreaterThan(0);
      expect(headline.getByTestId("verdict-meaning")).toHaveTextContent(VERDICTS[verdict].meaning);
      expect(headline.queryByText("HHI of the movement") === null).toBe(flat);
    },
  );

  it.each(["no_change", "too_few_segments"] as const)(
    "hides the HHI figures of %s",
    async (verdict) => {
      mockApi({
        "/decomposition/concentration": () => withScope("total", { ...FLAT, verdict }),
      });
      renderApp("/tree?view=concentration");
      await screen.findByRole("heading", { name: "Concentration of the change" });
      expect(screen.queryByText("HHI of the movement")).not.toBeInTheDocument();
    },
  );

  it("reads the figures of a localized change from the response", async () => {
    await open();
    const total = data.scopes.find((s) => s.id === "total");
    const headline = panel("Concentration of the change");
    expect(headline.getAllByText("Localized").length).toBeGreaterThan(0);
    const share = Math.round((total?.top_share?.value ?? 0) * 100);
    expect(headline.getAllByText(`${share}%`).length).toBeGreaterThan(0);
    expect(headline.getByText("HHI of the movement")).toBeInTheDocument();
  });

  it("explains HHI, the share of the movement and the share of the size in plain words", async () => {
    const { user } = await open();
    await user.click(screen.getByText("How to read these figures"));
    for (const term of ["HHI", "Share of the movement", "Share of the size"]) {
      expect(screen.getByText(`${term}:`)).toBeInTheDocument();
    }
  });

  it("says in the answer's words that the split is accounting, not a cause", async () => {
    await open();
    expect(
      screen.getByText(/accounting split of the change, not evidence of a cause/),
    ).toBeVisible();
  });

  it("states a residual only when it is not zero", async () => {
    mockApi();
    renderApp("/tree?view=concentration");
    await screen.findByRole("heading", { name: "Concentration of the change" });
    expect(screen.queryByTestId("residual")).not.toBeInTheDocument();
  });

  it("states a residual that is not zero", async () => {
    mockApi({
      "/decomposition/concentration": () => ({
        ...data,
        residual: { ...data.residual, value: 12.5 },
      }),
    });
    renderApp("/tree?view=concentration");
    expect(await screen.findByTestId("residual")).toHaveTextContent("Residual");
  });
});

describe("the scope", () => {
  it("offers the total and every factor and follows the choice in the verdict and the list", async () => {
    const { user } = await open();
    const factor = data.scopes.find((s) => s.id !== "total" && s.top.length > 0);
    if (!factor) throw new Error("fixture without a factor scope");
    await choose(user, "Scope", factor.label);
    const headline = panel("Concentration of the change");
    expect(headline.getAllByText(VERDICTS[factor.verdict].label).length).toBeGreaterThan(0);
    const largest = panel("Largest segments");
    const first = factor.top[0];
    expect(
      largest.getByRole("button", { name: `Filter by ${segmentLabel(meta, first?.key ?? {})}` }),
    ).toBeInTheDocument();
    expect(screen.getByText(new RegExp(`scope: ${factor.label}`))).toBeInTheDocument();
  });

  it("copes with a factor that moved only by cent rounding: no ratios, nothing in the list", async () => {
    const factor = data.scopes.find((s) => s.id !== "total");
    if (!factor) throw new Error("fixture without a factor scope");
    mockApi({
      "/decomposition/concentration": () =>
        withScope(factor.id, {
          ...FLAT,
          verdict: "no_change",
          effect: withValue(factor.effect, 0.004),
        }),
    });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    renderApp("/tree?view=concentration");
    await screen.findByRole("heading", { name: "Concentration of the change" });
    await choose(user, "Scope", factor.label);
    const headline = panel("Concentration of the change");
    expect(headline.getAllByText("No change").length).toBeGreaterThan(0);
    expect(headline.getByText(/did not move, or only by rounding/)).toBeInTheDocument();
    expect(headline.queryByText("HHI of the movement")).not.toBeInTheDocument();
    expect(
      panel("Largest segments").getByText("No segment moved in this scope."),
    ).toBeInTheDocument();
    // The line of that factor in the list of factors has dashes, not zeros or a crash.
    const row = headline.getByRole("row", { name: new RegExp(`^${factor.label}`) });
    expect(within(row).getAllByText("—").length).toBeGreaterThan(0);
    expect(row).not.toHaveTextContent(/\b0%/);
    // The treemap and the other scopes are intact.
    expect(screen.getByRole("heading", { name: "Treemap of the change" })).toBeInTheDocument();
  });

  it("names no segment for a factor with one value for the whole selection", async () => {
    const shared = data.scopes.find((s) => s.verdict === "shared_factor");
    if (!shared) throw new Error("fixture without a shared factor");
    expect(meta.factors.find((f) => f.id === shared.id)?.shared).toBe(true);
    const { user } = await open();
    await choose(user, "Scope", shared.label);
    const headline = panel("Concentration of the change");
    expect(
      headline.getByText(/^One value for the whole selection\. Filter by a value/),
    ).toBeVisible();
    expect(headline.queryByText("HHI of the movement")).not.toBeInTheDocument();
    const row = headline.getByRole("row", { name: new RegExp(`^${shared.label}`) });
    expect(row).toHaveTextContent("Not located");
    expect(row).not.toHaveTextContent(/Localized|Systemic|%/);
    const largest = panel("Largest segments");
    expect(largest.queryByRole("table")).not.toBeInTheDocument();
    expect(largest.getByText(/no segment can be named/)).toBeVisible();
    // Its tile is drawn with its total, and holds no segments.
    const tile = buildTiles(data, meta)?.children?.find((c) => c.factor === shared.id);
    expect(tile?.effect).toBe(shared.effect.value);
    expect(tile?.children).toBeUndefined();
  });

  it("lists the factors with their own verdicts", async () => {
    await open();
    const headline = panel("Concentration of the change");
    for (const s of data.scopes.filter((x) => x.id !== "total")) {
      const row = headline.getByRole("row", { name: new RegExp(`^${s.label}`) });
      expect(row).toHaveTextContent(VERDICTS[s.verdict].label);
    }
  });
});

describe("the treemap", () => {
  const chartOf = () => {
    const host = document.querySelector<HTMLElement>("[data-chart][aria-label^='Treemap']");
    const chart = host ? echarts.getInstanceByDom(host) : null;
    if (!chart) throw new Error("no treemap");
    return chart as unknown as { trigger: (n: string, e: unknown) => void };
  };
  const click = (id: string) => {
    // The chart has no layout in jsdom, so the click is raised the way ECharts raises it.
    act(() => {
      chartOf().trigger("click", { seriesIndex: 0, data: { id } });
    });
  };
  const root = buildTiles(data, meta);
  const factor = splitFactor(root);
  const klass = factor?.children?.[0];
  if (!root || !factor || !klass) throw new Error("fixture without three levels");

  it("describes itself in words and draws a legend with a sign as well as a colour", async () => {
    await open();
    const chart = document.querySelector("[data-chart][aria-label^='Treemap']");
    expect(chart?.getAttribute("aria-label")).toContain(data.metric_label);
    expect(chart?.getAttribute("aria-label")).toContain("Area is size, colour is effect");
    expect(screen.getByRole("list", { name: "Colours" })).toHaveTextContent("▲ rise, ▼ fall");
  });

  it("zooms into a tile with smaller ones, shows the way and leads back by the keyboard", async () => {
    const { user } = await open();
    const nav = () => within(screen.getByRole("navigation", { name: "Zoom path" }));
    expect(nav().getByRole("button", { name: "Zoom out" })).toBeDisabled();
    click(factor.id);
    expect(nav().getByText(factor.name)).toHaveAttribute("aria-current", "location");
    expect(nav().getByRole("button", { name: data.metric_label })).toBeEnabled();
    click(klass.id);
    expect(nav().getByText(klass.name)).toHaveAttribute("aria-current", "location");
    expect(nav().getByRole("button", { name: factor.name })).toBeInTheDocument();
    // One step up, then to the total by the path.
    await user.click(nav().getByRole("button", { name: "Zoom out" }));
    expect(nav().getByText(factor.name)).toHaveAttribute("aria-current", "location");
    await user.click(nav().getByRole("button", { name: data.metric_label }));
    expect(nav().queryByText(factor.name)).not.toBeInTheDocument();
    expect(nav().getByRole("button", { name: "Zoom out" })).toBeDisabled();
  });

  it("keeps the zoom in the link by the names of the segment, not by a position", async () => {
    const { router } = await open();
    click(factor.id);
    click(klass.id);
    const text = new URLSearchParams(router.state.location.search).get("conc_zoom") ?? "";
    expect(text).toBe(encodeFocus(klass));
    expect(text).toContain(JSON.stringify(klass.path));
    const index = new Map(
      [root, ...(root.children ?? []), ...(factor.children ?? [])].map((t) => [t.id, t]),
    );
    expect(findFocus(root, index, text)).toBe(klass);
    // A segment that this answer does not have leads to the total, not to a neighbour.
    expect(findFocus(root, index, `${factor.factor ?? ""}:{"x":"gone"}`)).toBe(root);
    expect(findFocus(root, index, undefined)).toBe(root);
    // Back in the browser is one step out.
    await act(() => router.navigate(-1));
    const nav = within(screen.getByRole("navigation", { name: "Zoom path" }));
    expect(nav.getByText(factor.name)).toHaveAttribute("aria-current", "location");
  });

  it("zooms by the buttons without a pointer", async () => {
    const { user } = await open();
    await choose(user, "Tile", new RegExp(`^${factor.name}$`));
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    const nav = within(screen.getByRole("navigation", { name: "Zoom path" }));
    expect(nav.getByText(factor.name)).toHaveAttribute("aria-current", "location");
    // The tile in focus is still the selected one, and a factor has no segment to filter by.
    expect(screen.getByTestId("selected-tile")).toHaveTextContent("no segment to filter by");
    expect(screen.getByRole("button", { name: "Filter by the selected tile" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Zoom in" })).toBeDisabled();
  });

  it("selects a tile without smaller ones and does not zoom into it", async () => {
    const three = threeLevels();
    await open("/tree?view=concentration", {
      "/meta/schema": () => three.meta,
      "/decomposition/concentration": () => three.data,
    });
    const tiles = buildTiles(three.data, three.meta);
    const leaf = splitFactor(tiles)?.children?.[0]?.children?.[0]?.children?.[0];
    if (!leaf) throw new Error("no leaf");
    click(leaf.id);
    // Nothing to zoom into: the view stays where it was and the tile is only selected.
    const nav = within(screen.getByRole("navigation", { name: "Zoom path" }));
    expect(nav.getByText(data.metric_label)).toHaveAttribute("aria-current", "location");
    const path = Object.entries(leaf.path)
      .map(([d, v]) => `${dimensionLabel(three.meta, d)} ${valueLabel(three.meta, d, v)}`)
      .join(", ");
    expect(await screen.findByRole("button", { name: `Filter by ${path}` })).toBeEnabled();
  });

  it("filters the page by the selected tile, through the link", async () => {
    const { user, router } = await open();
    await choose(user, "Tile", new RegExp(`^${factor.name} › ${klass.name}$`));
    const label = Object.entries(klass.path)
      .map(([d, v]) => `${dimensionLabel(meta, d)} ${valueLabel(meta, d, v)}`)
      .join(", ");
    await user.click(screen.getByRole("button", { name: `Filter by ${label}` }));
    expect(parseFilters(params(router).get("filters"))).toEqual(
      Object.fromEntries(Object.entries(klass.path).map(([d, v]) => [d, [v]])),
    );
  });

  it("keeps the filters the page already has when it adds one", async () => {
    const [dimension, value] = Object.entries(klass.path)[0] ?? [];
    if (!dimension || !value) throw new Error("no path");
    const other = meta.dimensions.find((d) => d.id !== dimension && meta.segment_by.includes(d.id));
    if (!other) throw new Error("no second dimension");
    const start = encodeFilters({ [other.id]: [other.values[0] ?? ""] });
    const { user, router } = await open(
      `/tree?view=concentration&filters=${encodeURIComponent(start ?? "")}`,
    );
    await choose(user, "Tile", new RegExp(`^${factor.name} › ${klass.name}$`));
    await user.click(
      screen.getByRole("button", {
        name: `Filter by ${dimensionLabel(meta, dimension)} ${valueLabel(meta, dimension, value)}`,
      }),
    );
    const filters = parseFilters(params(router).get("filters"));
    expect(filters?.[other.id]).toEqual([other.values[0]]);
    expect(filters?.[dimension]).toEqual([value]);
  });

  it("has the numbers of the chart in a table, one row per node, tile by tile", async () => {
    const { user } = await open();
    await user.click(
      screen.getByRole("button", { name: /Show as table.*Hierarchy of the change/ }),
    );
    const table = within(
      screen.getByRole("region", { name: `Hierarchy of the change of ${data.metric_label}` }),
    );
    const body = table.getAllByRole("row").slice(1);
    expect(body).toHaveLength(data.nodes.length);
    const tiles = indexTiles(root);
    expect(tiles.size).toBe(data.nodes.filter((n) => n.size.value > 0).length);
    for (const row of body.slice(0, 12)) {
      const first = within(row).getAllByRole("rowheader")[0];
      const node = nodeRows(data).find(
        (r) => (r.trail.join(" › ") || r.node.label) === first?.textContent,
      );
      expect(node).toBeDefined();
      expect(tiles.get(node?.node.id ?? "")?.effect).toBe(node?.node.effect.value);
    }
    // The same numbers as the tooltip of the tile.
    expect(tiles.get(klass.id)?.base).toBe(data.nodes.find((n) => n.id === klass.id)?.base.value);
  });

  it("filters the page from a row of the table", async () => {
    const { user, router } = await open();
    await user.click(
      screen.getByRole("button", { name: /Show as table.*Hierarchy of the change/ }),
    );
    const node = data.nodes.find(
      (n) => n.level === "dimension" && Object.keys(n.path).length === 2,
    );
    if (!node) throw new Error("no leaf node");
    const label = Object.entries(node.path)
      .map(([d, v]) => `${dimensionLabel(meta, d)} ${valueLabel(meta, d, v)}`)
      .join(", ");
    await user.click(
      screen.getAllByRole("button", { name: `Filter by ${label}` })[0] as HTMLElement,
    );
    expect(parseFilters(params(router).get("filters"))).toEqual(
      Object.fromEntries(Object.entries(node.path).map(([d, v]) => [d, [v]])),
    );
  });

  it("filters the page from the list of the largest segments", async () => {
    const { user, router } = await open();
    const top = data.scopes[0]?.top[0];
    if (!top) throw new Error("no top segment");
    await user.click(
      screen.getByRole("button", { name: `Filter by ${segmentLabel(meta, top.key)}` }),
    );
    expect(parseFilters(params(router).get("filters"))).toEqual(
      Object.fromEntries(Object.entries(top.key).map(([d, v]) => [d, [v]])),
    );
  });

  it("names the segments that have no area and keeps them in the table", async () => {
    const [leaf] = data.nodes.filter((n) => n.level === "dimension" && n.path["branch"]);
    mockApi({
      "/decomposition/concentration": () => ({
        ...data,
        not_drawn: { ...data.not_drawn, value: 1 },
        nodes: data.nodes.map((n) =>
          n.id === leaf?.id ? { ...n, size: { ...n.size, value: 0 } } : n,
        ),
      }),
    });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    renderApp("/tree?view=concentration");
    expect(await screen.findByTestId("not-drawn")).toHaveTextContent(/no tile/);
    await user.click(screen.getByRole("button", { name: /Show as table.*Hierarchy/ }));
    const region = screen.getByRole("region", { name: /^Hierarchy of the change/ });
    expect(
      within(region).getByRole("columnheader", { name: /In the treemap/ }),
    ).toBeInTheDocument();
    expect(within(region).getAllByText("No").length).toBeGreaterThan(0);
  });

  it("says nothing about segments when all of them are drawn", async () => {
    await open();
    expect(screen.queryByTestId("not-drawn")).not.toBeInTheDocument();
  });
});

describe("the number of dimensions", () => {
  it("offers every order for three dimensions and asks the API for the one chosen", async () => {
    const three = threeLevels();
    const { api, user, router } = await open("/tree?view=concentration", {
      "/meta/schema": () => three.meta,
      "/decomposition/concentration": () => three.data,
    });
    await user.click(screen.getByRole("combobox", { name: /^Order of the dimensions/ }));
    expect(await screen.findAllByRole("option")).toHaveLength(6);
    const wanted = ["third", "class", "branch"];
    await user.click(
      screen.getByRole("option", {
        name: wanted.map((d) => dimensionLabel(three.meta, d)).join(" › "),
      }),
    );
    expect(params(router).get("conc_dims")).toBe(wanted.join(","));
    await waitFor(() => {
      expect(calls(api).at(-1)?.url.searchParams.getAll("dims")).toEqual(wanted);
    });
  });

  it("shows the third level after zooming to the second", async () => {
    const three = threeLevels();
    const { user } = await open("/tree?view=concentration", {
      "/meta/schema": () => three.meta,
      "/decomposition/concentration": () => three.data,
    });
    const factorTile = splitFactor(buildTiles(three.data, three.meta));
    const klass = factorTile?.children?.[0];
    if (!factorTile || !klass) throw new Error("no class tile");
    await choose(user, "Tile", new RegExp(`^${factorTile.name} › ${klass.name}$`));
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    await user.click(screen.getByRole("combobox", { name: /^Tile/ }));
    const options = (await screen.findAllByRole("option")).map((o) => o.textContent);
    expect(options.some((o) => o.includes("Third x"))).toBe(true);
  });

  it("has no choice of order for one dimension, and draws two levels", async () => {
    const one = oneLevel();
    const { api } = await open("/tree?view=concentration", {
      "/meta/schema": () => one.meta,
      "/decomposition/concentration": () => one.data,
    });
    expect(screen.queryByRole("combobox", { name: /^Order of the dimensions/ })).toBeNull();
    await waitFor(() => {
      expect(calls(api).at(-1)?.url.searchParams.getAll("dims")).toEqual(["class"]);
    });
    const tiles = buildTiles(one.data, one.meta);
    const split = tiles?.children?.filter((f) => f.children) ?? [];
    expect(split.length).toBeGreaterThan(0);
    expect(split.every((f) => f.children?.every((c) => !c.children))).toBe(true);
    expect(screen.getByRole("heading", { name: "Treemap of the change" })).toBeInTheDocument();
  });
});

describe("states", () => {
  it("shows an error of the API with a way to try again, and recovers", async () => {
    let fail = true;
    mockApi({
      "/decomposition/concentration": () =>
        fail
          ? new Response(
              JSON.stringify({
                code: "invalid_dims",
                message: "The order of the dimensions is not one of the profile's.",
                trace_id: "t-1",
                details: {},
              }),
              { status: 422 },
            )
          : data,
    });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    renderApp("/tree?view=concentration");
    expect(
      await screen.findByText("The order of the dimensions is not one of the profile's."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Treemap of the change" }),
    ).not.toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("heading", { name: "Treemap of the change" }),
    ).toBeInTheDocument();
  });

  it("shows an empty state when the selection has no segments", async () => {
    mockApi({
      "/decomposition/concentration": () => ({
        ...data,
        segments: { ...data.segments, value: 0 },
        nodes: [],
        scopes: [],
      }),
    });
    renderApp("/tree?view=concentration");
    expect(await screen.findByText("No segments in this selection")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Treemap of the change" }),
    ).not.toBeInTheDocument();
  });

  it("shows a loading state before the answer", async () => {
    let release: (v: unknown) => void = () => undefined;
    const gate = new Promise((resolve) => {
      release = resolve;
    });
    mockApi({ "/decomposition/concentration": async () => (await gate, data) });
    renderApp("/tree?view=concentration");
    expect(await screen.findByRole("status", { name: "Loading" })).toBeInTheDocument();
    release(null);
    expect(
      await screen.findByRole("heading", { name: "Treemap of the change" }),
    ).toBeInTheDocument();
  });
});
