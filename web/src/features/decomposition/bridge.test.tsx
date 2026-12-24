import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { downloadReport, type Report } from "@/lib/excel";
import { month, period } from "@/lib/format";
import { fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import { bridgeParts, worstResidual } from "./bridge";
import { monthsBetween, moveRange } from "./BridgeView";

vi.mock("@/lib/excel", { spy: true });

const { bridge, meta } = fixtures;
const order = meta.factors.map((f) => f.id);
const params = (search: string) => new URLSearchParams(search);
const calls = (all: { url: URL }[]) =>
  all.filter((c) => c.url.pathname.endsWith("/bridge")).map((c) => c.url.searchParams);

describe("bridge data", () => {
  it("draws parts that add up to the net change of every month", () => {
    const parts = bridgeParts(bridge, order);
    for (const s of bridge.steps) {
      const total = parts.reduce((t, p) => t + p.of(s), 0);
      expect(total).toBeCloseTo(s.change.value, 2);
    }
    expect(Math.abs(worstResidual(bridge)?.value ?? 1)).toBeLessThan(0.005);
  });

  it("keeps the colour of a factor when the metric has fewer factors", () => {
    const all = bridgeParts(bridge, order);
    const [, ...rest] = bridge.factors;
    const fewer = bridgeParts({ ...bridge, factors: rest }, order);
    for (const p of fewer) expect(p.color).toBe(all.find((x) => x.id === p.id)?.color);
    expect(new Set(all.map((p) => p.color)).size).toBe(all.length);
  });
});

describe("the range", () => {
  const range = { period_from: "2024-01-01", period_to: "2025-01-01" };

  it("lists the months of a half-open period", () => {
    expect(monthsBetween("2024-11-01", "2025-02-01")).toEqual([
      "2024-11-01",
      "2024-12-01",
      "2025-01-01",
    ]);
  });

  it("never crosses its ends and never exceeds what the API takes", () => {
    expect(moveRange(range, "first", "2024-06-01").period_from).toBe("2024-06-01");
    expect(moveRange(range, "first", "2025-03-01")).toEqual({
      period_from: "2025-03-01",
      period_to: "2025-04-01",
    });
    expect(moveRange(range, "last", "2023-05-01")).toEqual({
      period_from: "2023-05-01",
      period_to: "2023-06-01",
    });
    const long = moveRange(range, "last", "2029-12-01");
    expect(monthsBetween(long.period_from, long.period_to)).toHaveLength(36);
  });
});

describe("the view over time", () => {
  it("is reached by the switch, hides the pair of periods and keeps the choice in the link", async () => {
    const api = mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/tree");
    await user.click(await screen.findByRole("radio", { name: "Over time" }));
    expect(await screen.findByRole("heading", { name: "Factor bridge" })).toBeInTheDocument();
    expect(params(router.state.location.search).get("view")).toBe("bridge");
    expect(screen.queryByRole("button", { name: /^Period/ })).toBeNull();
    expect(screen.getByRole("heading", { name: "Sum over the range" })).toBeInTheDocument();
    expect(screen.getByTestId("bridge-residual")).toHaveTextContent("0.00");

    await user.click(screen.getByRole("radio", { name: "Same month last year" }));
    await waitFor(() => {
      expect(calls(api).at(-1)?.get("step")).toBe("yoy");
    });
  });

  it("asks for the chosen months and forgets them with the filters", async () => {
    const api = mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/tree?view=bridge");
    await screen.findByRole("heading", { name: "Factor bridge" });
    const first = meta.data_span.first_month;
    await choose(user, "First month", month(first));
    await waitFor(() => {
      expect(calls(api).at(-1)?.get("period_from")).toBe(first);
    });
    await user.click(screen.getByRole("button", { name: "Reset Filters" }));
    expect(router.state.location.search).toBe("?view=bridge");
  });

  it("opens the decomposition of a month from the keyboard-reachable table", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/tree?view=bridge");
    const step = bridge.steps.at(-1);
    if (!step) throw new Error("fixture without steps");
    await user.click(
      await screen.findByRole("button", {
        name: `Open ${month(step.base.start)} to ${month(step.comparison.start)}`,
      }),
    );
    const link = params(router.state.location.search);
    expect(link.get("view")).toBeNull();
    expect([link.get("base_from"), link.get("period_to")]).toEqual([
      step.base.start,
      step.comparison.end,
    ]);
    expect(await screen.findByRole("heading", { name: "KPI tree" })).toBeInTheDocument();
  });

  it("shows no sum for overlapping steps", async () => {
    mockApi({ "/decomposition/bridge": () => ({ ...bridge, step: "yoy", totals: null }) });
    renderApp("/tree?view=bridge&step=yoy");
    expect(await screen.findByText(/^No sum is shown/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Sum over the range" })).toBeNull();
  });

  it("says why there is nothing to compare", async () => {
    mockApi({ "/decomposition/bridge": () => ({ ...bridge, steps: [], totals: null }) });
    renderApp("/tree?view=bridge&step=yoy");
    expect(await screen.findByText("No month can be compared")).toBeInTheDocument();
  });

  it("exports its own range, not the pair of periods in the link", async () => {
    const download = vi.mocked(downloadReport).mockResolvedValue();
    mockApi();
    const user = userEvent.setup();
    renderApp("/tree?view=bridge");
    await screen.findByRole("heading", { name: "Effects by month" });
    await user.click(screen.getByRole("button", { name: "Export Excel" }));
    const report = download.mock.lastCall?.[0] as Report;
    expect(report.facts.filter(([name]) => name === "Period")).toEqual([
      ["Period", period(bridge.period.start, bridge.period.end)],
    ]);
    expect(report.rows).toHaveLength(bridge.steps.length);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(bridge.steps.length + 1);
  });
});
