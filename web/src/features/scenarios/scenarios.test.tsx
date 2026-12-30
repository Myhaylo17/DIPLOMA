import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Scenario, ScenarioIn } from "@/api/types";
import openapi from "../../../../docs/openapi.json";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { filtersDiffer, leverRows, pickScenarios, spreadOf } from "./compare";
import { firstRun, MAX_TRIES, NAME_MAX, runName } from "./rerun";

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

  it("states no chance for a run in which every draw gave the same change", async () => {
    const sure = {
      ...simulate,
      profit: { ...simulate.profit, uncertain: false },
    } as typeof simulate;
    const run = saved("a", 1, { result: sure });
    expect(spreadOf(run, "profit")?.probability).toBeNull();
    expect(spreadOf(run, "revenue")?.probability).not.toBeNull();
    mockApi({ "/whatif/scenarios": () => ({ scenarios: [run] }) });
    renderApp("/scenarios?outcome=profit");
    const card = await screen.findByRole("region", { name: /^Scenario A/ });
    expect(card).toHaveTextContent("No spread");
    expect(card).not.toHaveTextContent("99.9%");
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
    // Only the way to run it again: nothing that would explain a number of other data.
    expect(
      within(stale)
        .queryAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Run again on current data"]);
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

const RERUN = "Run again on current data";
const stale = (id: string, day: number, more: Partial<Scenario> = {}) =>
  saved(id, day, { stale: true, data_version: "before", ...more });

/** A scenario store: names are unique, a name in `taken` answers 409 once for each try. */
function store(initial: Scenario[], options: { reject?: (name: string) => Response | null } = {}) {
  const list = [...initial];
  const posts: ScenarioIn[] = [];
  const calls = mockApi({
    "/whatif/scenarios": ({ init }) => {
      if (init?.method !== "POST") return { scenarios: list };
      const body = JSON.parse(init.body as string) as ScenarioIn;
      posts.push(body);
      const refused = options.reject?.(body.name);
      if (refused) return refused;
      if (list.some((s) => s.name === body.name)) return conflict();
      const made = saved(`run${posts.length}`, 9, { name: body.name });
      list.push(made);
      return made;
    },
  });
  return { list, posts, calls };
}

const conflict = () =>
  new Response(
    JSON.stringify({ code: "scenario_name_exists", message: "Name exists.", trace_id: "t" }),
    { status: 409 },
  );

describe("running a scenario again", () => {
  it("is offered on a scenario of older data and on no other", async () => {
    store([stale("old", 1), saved("new", 2)]);
    renderApp("/scenarios");
    expect(
      within(await card("Scenario A: Plan old")).getByRole("button", { name: RERUN }),
    ).toBeEnabled();
    expect(
      within(await card("Scenario B: Plan new")).queryByRole("button", { name: RERUN }),
    ).toBeNull();
  });

  it("posts the stored levers, filters and elasticity under the next name and keeps the old one", async () => {
    const user = userEvent.setup();
    const old = stale("old", 1, { filters: { [lever.by ?? "x"]: [key] }, use_elasticity: false });
    const { posts, list, calls } = store([old, saved("new", 2)]);
    const { router } = renderApp("/scenarios");
    await user.click(
      within(await card("Scenario A: Plan old")).getByRole("button", { name: RERUN }),
    );

    expect(await screen.findByText(/was run again/)).toHaveTextContent(
      "Plan old was run again on current data and saved as Plan old (run 2).",
    );
    expect(posts).toEqual([
      {
        name: "Plan old (run 2)",
        levers: old.levers,
        filters: old.filters,
        use_elasticity: false,
      },
    ]);
    expect(list.find((s) => s.id === "old")).toEqual(old);
    expect(
      calls.filter((c) => c.init?.method && c.init.method !== "POST" && c.init.method !== "GET"),
    ).toEqual([]);
    // The new run takes the place of the old one in the link; the old one waits in the picker.
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("compare")).toBe("run1,new");
    });
    expect(await card("Scenario A: Plan old (run 2)")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /^Plan old(?! \()/ })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Plan old \(run 2\)/ })).toBeChecked();
  });

  it("tries the next number when the name is taken, at most twenty times", async () => {
    const user = userEvent.setup();
    const { posts } = store([stale("old", 1)], {
      reject: (name) => (/\(run ([2-4])\)$/.test(name) ? conflict() : null),
    });
    renderApp("/scenarios");
    await user.click(
      within(await card("Scenario A: Plan old")).getByRole("button", { name: RERUN }),
    );
    await screen.findByText(/saved as Plan old \(run 5\)/);
    expect(posts.map((p) => p.name)).toEqual([2, 3, 4, 5].map((n) => `Plan old (run ${n})`));
  });

  it("gives up after twenty names and says which were taken", async () => {
    const user = userEvent.setup();
    const { posts } = store([stale("old", 1)], { reject: () => conflict() });
    renderApp("/scenarios");
    const region = await card("Scenario A: Plan old");
    await user.click(within(region).getByRole("button", { name: RERUN }));
    expect(await within(region).findByRole("alert")).toHaveTextContent(
      "Plan old (run 2) to Plan old (run 21) are all taken",
    );
    expect(posts).toHaveLength(MAX_TRIES);
    expect(within(region).getByRole("button", { name: RERUN })).toBeEnabled();
  });

  it("shows another error next to the button without trying again", async () => {
    const user = userEvent.setup();
    const { posts } = store([stale("old", 1)], {
      reject: () =>
        new Response(
          JSON.stringify({
            code: "unknown_lever",
            message: "Lever gone is not known.",
            trace_id: "t",
          }),
          { status: 422 },
        ),
    });
    renderApp("/scenarios");
    const region = await card("Scenario A: Plan old");
    await user.click(within(region).getByRole("button", { name: RERUN }));
    expect(await within(region).findByRole("alert")).toHaveTextContent("Lever gone is not known.");
    expect(posts).toHaveLength(1);
    expect(screen.queryByText(/was run again/)).toBeNull();
  });

  it("keeps both new runs when two are started together", async () => {
    const user = userEvent.setup();
    const list = [stale("one", 1), stale("two", 2)];
    const waiting: (() => void)[] = [];
    mockApi({
      "/whatif/scenarios": ({ init }) => {
        if (init?.method !== "POST") return { scenarios: list };
        const { name } = JSON.parse(init.body as string) as ScenarioIn;
        const made = saved(name.includes("one") ? "one2" : "two2", 9, { name });
        return new Promise((resolve) => {
          waiting.push(() => {
            list.push(made);
            resolve(made);
          });
        });
      },
    });
    const { router } = renderApp("/scenarios?compare=one,two");
    for (const name of ["Scenario A: Plan one", "Scenario B: Plan two"]) {
      await user.click(within(await card(name)).getByRole("button", { name: RERUN }));
    }
    await waitFor(() => {
      expect(waiting).toHaveLength(2);
    });
    const compared = () => new URLSearchParams(router.state.location.search).get("compare");
    waiting[0]?.();
    await waitFor(() => {
      expect(compared()).toBe("one2,two");
    });
    await card("Scenario A: Plan one (run 2)");
    waiting[1]?.();
    await waitFor(() => {
      expect(compared()).toBe("one2,two2");
    });
  });

  it("does not lead back to the page when a run ends after it was left", async () => {
    const user = userEvent.setup();
    let finish: () => void = () => undefined;
    const old = stale("old", 1);
    mockApi({
      "/whatif/scenarios": ({ init }) =>
        init?.method === "POST"
          ? new Promise((resolve) => {
              finish = () => {
                resolve(saved("run", 9));
              };
            })
          : { scenarios: [old] },
    });
    const { router } = renderApp("/scenarios");
    await user.click(
      within(await card("Scenario A: Plan old")).getByRole("button", { name: RERUN }),
    );
    await act(() => router.navigate("/quality"));
    await act(async () => {
      finish();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(router.state.location.pathname).toBe("/quality");
    expect(router.state.location.search).not.toContain("compare");
  });

  it("saves one run for a double click", async () => {
    const user = userEvent.setup();
    const { posts } = store([stale("old", 1)]);
    renderApp("/scenarios");
    await user.dblClick(
      within(await card("Scenario A: Plan old")).getByRole("button", { name: RERUN }),
    );
    await screen.findByText(/saved as Plan old \(run 2\)/);
    expect(posts).toHaveLength(1);
  });

  it("counts a suffix up instead of stacking it", () => {
    expect(runName("Plan", 2)).toBe("Plan (run 2)");
    expect(firstRun("Plan")).toBe(2);
    expect(firstRun("Plan (run 2)")).toBe(3);
    expect(runName("Plan (run 2)", 3)).toBe("Plan (run 3)");
    expect(runName("Plan (run 9) (run 10)", 11)).toBe("Plan (run 9) (run 11)");
  });

  it("cuts the base so that the name fits what the API accepts", () => {
    expect(NAME_MAX).toBe(openapi.components.schemas.ScenarioIn.properties.name.maxLength);
    for (const name of [
      "x".repeat(NAME_MAX),
      `${"y".repeat(NAME_MAX - 9)} (run 2)`,
      "z ".repeat(60),
    ]) {
      for (const run of [2, 10, 21]) {
        const next = runName(name, run);
        expect(next.length).toBeLessThanOrEqual(NAME_MAX);
        expect(next.endsWith(` (run ${run})`)).toBe(true);
        expect(next).not.toMatch(/ {2}\(run/);
      }
    }
    expect(runName("x".repeat(NAME_MAX), 2)).toBe(`${"x".repeat(NAME_MAX - 8)} (run 2)`);
  });
});
