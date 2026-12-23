import { screen, within } from "@testing-library/react";
import type { BenchmarksResponse, MethodResult } from "@/api/types";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { failuresOf, FLOOR, precisionOption, ratioText, smallText } from "./charts";
import { defaultRun, readEvents, readMethods } from "./payload";

const { compare, benchmarks } = fixtures;
const method = (id: string): MethodResult => {
  const found = compare.methods.find((m) => m.method === id);
  if (!found) throw new Error(`fixture without ${id}`);
  return found;
};
const run = (id: string) => benchmarks.experiments.find((e) => e.id === id)?.runs[0];

describe("precision of the methods", () => {
  it("names the weakness of every method", () => {
    expect(failuresOf(method("lmdi"))).toEqual([]);
    expect(failuresOf(method("shapley"))).toEqual([]);
    expect(failuresOf(method("laspeyres"))).toEqual(["residual"]);
    expect(failuresOf(method("paasche"))).toEqual(["residual"]);
    expect(failuresOf(method("sequential"))).toEqual(["order"]);
  });

  it("draws zero at the floor and calls it exact", () => {
    const zero = { ...method("lmdi"), order_spread: { value: 0, explain_key: "k" } };
    const series = precisionOption({ ...compare, methods: [zero] }).series as {
      data: { value: number; label: { formatter: string } }[];
    }[];
    expect(series[1]?.data[0]).toMatchObject({
      value: FLOOR,
      label: { formatter: "0 (exact)" },
    });
    expect(smallText(7e-19)).toBe("7.0e−19"); // below the floor, but not zero
    expect(ratioText(1194.19)).toBe("×1,194.19 of P0 + P1");
  });

  it("grows bars from the left edge, so that shorter is better", () => {
    const axis = precisionOption(compare).xAxis as { min: number; startValue: number };
    expect(axis.startValue).toBe(axis.min);
  });
});

describe("stored payloads", () => {
  it("reads the experiments it knows", () => {
    expect(readEvents(run("e1")?.payload)?.events.length).toBeGreaterThan(3);
    expect(readMethods(run("e3")?.payload)?.methods.length).toBe(compare.methods.length);
  });

  it.each([null, 1, [], {}, { events: [{}], target_error: 0.02 }, { methods: { x: 1 } }])(
    "returns null for %j",
    (payload) => {
      expect(readEvents(payload)).toBeNull();
      expect(readMethods(payload)).toBeNull();
    },
  );

  it("prefers the run of the data on screen", () => {
    const runs = benchmarks.experiments.find((e) => e.runs.length > 1)?.runs ?? [];
    expect(runs.length).toBeGreaterThan(1);
    expect(defaultRun(runs, runs[1]?.run_id ?? "")).toBe(runs[1]);
    expect(defaultRun(runs, "unknown")).toBe(runs[0]);
  });
});

describe("Methods Lab page", () => {
  it("compares the methods and marks what was not run", async () => {
    mockApi();
    renderApp("/methods");
    const table = await screen.findByRole("region", { name: /^Effects on .* by method$/ });
    expect(within(table).getAllByRole("row")).toHaveLength(compare.methods.length + 1);
    const idle = benchmarks.experiments.filter((e) => e.runs.length === 0);
    expect(await screen.findAllByText("Not run yet")).toHaveLength(idle.length);
  });

  it("keeps the sign of a residual, on screen and in the order of Laspeyres and Paasche", async () => {
    const signed: typeof compare = {
      ...compare,
      methods: compare.methods.map((m) =>
        m.method === "paasche" ? { ...m, residual: { ...m.residual, value: -1234.5 } } : m,
      ),
    };
    mockApi({ "/decomposition/compare": () => signed });
    renderApp("/methods");
    const label = method("paasche").label;
    const row = (await screen.findAllByRole("row")).find((r) => r.textContent.startsWith(label));
    if (!row) throw new Error("no row");
    expect(within(row).getByRole("button", { name: /^Residual: \u22121,234\.50/ })).toBeVisible();
  });

  it("survives a stored file of an unknown shape", async () => {
    const odd: BenchmarksResponse = {
      experiments: benchmarks.experiments.map((e) => ({
        ...e,
        runs: e.runs.map((r) => ({ ...r, payload: { other: true } })),
      })),
    };
    mockApi({ "/benchmarks": () => odd });
    renderApp("/methods");
    expect(await screen.findByRole("heading", { name: "All experiments" })).toBeInTheDocument();
    expect(screen.queryByText("E1: planted vs found")).not.toBeInTheDocument();
  });
});
