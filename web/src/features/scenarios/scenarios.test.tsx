import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Scenario } from "@/api/types";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { filtersDiffer, leverRows, pickScenarios, spreadOf } from "./compare";

const { simulate, meta } = fixtures;
const [lever] = meta.whatif?.levers ?? [];
if (!lever) throw new Error("fixture without levers");
const key = meta.dimensions.find((d) => d.id === lever.by)?.values[0] ?? "";

function saved(id: string, day: number, more: Partial<Scenario> = {}): Scenario {
  return {
    id,
    name: `Plan ${id}`,
    profile: meta.profile.id,
    created_at: `2026-03-0${day}T10:00:00+00:00`,
    data_version: simulate.data_version,
    stale: false,
    levers: { [lever?.id ?? ""]: { [key]: day / 100 } },
    use_elasticity: true,
    filters: {},
    result: simulate,
    ...more,
  };
}

const four = [saved("one", 1), saved("two", 2), saved("three", 3), saved("four", 4)];
const withScenarios = (scenarios: Scenario[]) =>
  mockApi({ "/whatif/scenarios": () => ({ scenarios }) });
const card = (name: string) => screen.findByRole("region", { name });

describe("which scenarios are compared", () => {
  it("takes the three newest, oldest first, unless the link names others", () => {
    expect(pickScenarios(four, undefined).map((s) => s.id)).toEqual(["two", "three", "four"]);
    expect(pickScenarios(four, "four,gone,one").map((s) => s.id)).toEqual(["four", "one"]);
  });

  it("keeps the saving order of runs saved within one second", () => {
    const same = ["first", "second", "third", "fourth"].map((id) => saved(id, 1));
    expect(pickScenarios(same, undefined).map((s) => s.id)).toEqual(["second", "third", "fourth"]);
  });

  it("lists every moved lever once and notices different filters", () => {
    expect(leverRows(four)).toEqual([{ lever: lever.id, key }]);
    expect(filtersDiffer(four)).toBe(false);
    expect(filtersDiffer([saved("a", 1), saved("b", 2, { filters: { x: ["y"] } })])).toBe(true);
  });

  it("reads the 90 % interval of the stored run", () => {
    const spread = spreadOf(saved("a", 1), "revenue");
    const stored = simulate.revenue.intervals.find((i) => i.coverage === 0.9);
    expect(spread?.low.value).toBe(stored?.low.value);
    expect(spread?.high.value).toBe(stored?.high.value);
    expect(spreadOf(saved("a", 1, { result: null }), "revenue")).toBeNull();
  });
});

describe("Scenario Comparison page", () => {
  it("says how to get the first scenario", async () => {
    withScenarios([]);
    renderApp("/scenarios");
    expect(await screen.findByText("No saved scenarios yet")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "What-If Simulator" }).length).toBeGreaterThan(1);
  });

  it("shows three side by side and keeps the choice in the link", async () => {
    const user = userEvent.setup();
    withScenarios(four);
    const { router } = renderApp("/scenarios");
    expect(await screen.findByText("Baseline vs A vs B vs C")).toBeInTheDocument();
    expect(await card("Scenario A: Plan two")).toBeInTheDocument();
    expect(await card("Scenario C: Plan four")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Plan one/ })).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: /Plan three/ }));
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("compare")).toBe("two,four");
    });
    expect(screen.getByText("Baseline vs A vs B")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Plan one/ })).toBeEnabled();
  });

  it("keeps at least one scenario ticked", async () => {
    withScenarios(four);
    renderApp("/scenarios?compare=two");
    expect(await screen.findByRole("checkbox", { name: /Plan two/ })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: /Plan one/ })).toBeEnabled();
  });

  it("states the data label and the version, and compares levers and risks", async () => {
    withScenarios(four.slice(0, 2));
    renderApp("/scenarios");
    const first = await card("Scenario A: Plan one");
    expect(within(first).getByText(meta.profile.data_label)).toBeInTheDocument();
    expect(within(first).getByText(`data ${simulate.data_version}`)).toBeInTheDocument();
    const table = screen.getByRole("table", { name: /Levers and risks/ });
    expect(within(table).getByText("+1%")).toBeInTheDocument();
    expect(within(table).getByText("+2%")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Export/ })).toBeInTheDocument();
  });

  it("does not offer to explain a result saved on older data", async () => {
    withScenarios([saved("old", 1, { stale: true, data_version: "before" }), saved("new", 2)]);
    renderApp("/scenarios");
    const stale = await card("Scenario A: Plan old");
    expect(within(stale).getByText("Saved on older data")).toBeInTheDocument();
    expect(within(stale).queryAllByRole("button")).toHaveLength(0);
    const fresh = await card("Scenario B: Plan new");
    expect(within(fresh).getAllByRole("button").length).toBeGreaterThan(0);
  });

  it("switches the outcome through the link", async () => {
    const user = userEvent.setup();
    withScenarios(four.slice(0, 2));
    const { router } = renderApp("/scenarios");
    const revenue = meta.metrics.find((m) => m.id === "revenue")?.label ?? "";
    await user.click(await screen.findByRole("radio", { name: revenue }));
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("outcome")).toBe("revenue");
    });
    expect(screen.getByText(`Dumbbell: Δ ${revenue}, P5–Median–P95 (90%)`)).toBeInTheDocument();
  });
});
