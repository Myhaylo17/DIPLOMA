import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { WhatIfResponse } from "@/api/types";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { robustnessRows, scaleDomain, stretches, VERDICTS } from "./RobustnessPanel";

const { simulate } = fixtures;
type Robustness = WhatIfResponse["robustness"][number];
const num = (value: number, node: string) => ({ value, explain_key: `whatif:n=${node}` });

function entry(i: number, change: Partial<Robustness> = {}): Robustness {
  return {
    group: simulate.elasticity[i]?.group ?? "",
    output: "profit",
    price_change: num(0.1, `p${i}`),
    verdict: "holds",
    effect: num(1_000_000, `e${i}`),
    break_even: [num(-1.02, `b${i}`)],
    gains_below: false,
    margin_se: num(1.9, `m${i}`),
    ...change,
  };
}
const show = async (robustness: Robustness[]) => {
  mockApi({ "/whatif/simulate": () => ({ ...simulate, robustness }) });
  renderApp("/what-if");
  const heading = await screen.findByRole("heading", { name: "Does the rate change hold up?" });
  return within(heading.closest(".panel") as HTMLElement);
};

describe("decision robustness", () => {
  it("comes with the recorded answer", () => {
    expect(robustnessRows(simulate)).toHaveLength(simulate.robustness.length);
    expect(simulate.robustness.length).toBeGreaterThan(0);
  });

  it("gives a verdict in words and the break-even as a number that can be explained", async () => {
    const panel = await show([
      entry(0),
      entry(1, { verdict: "undecided" }),
      entry(2, { verdict: "fails", effect: num(-5, "e") }),
    ]);
    const [holds, undecided, fails] = panel.getAllByRole("listitem");
    expect(within(holds as HTMLElement).getByText(VERDICTS.holds.label)).toBeInTheDocument();
    expect(holds).toHaveTextContent("pays off only while the elasticity stays above");
    expect(
      within(holds as HTMLElement).getByRole("button", { name: /Break-even elasticity/ }),
    ).toHaveTextContent("−1.02");
    expect(undecided).toHaveTextContent("both a gain and a loss");
    expect(fails).toHaveTextContent(VERDICTS.fails.label);
  });

  it("gives no amount where the reaction is not measured, and says why", async () => {
    const panel = await show([
      entry(0, { verdict: "unmeasured", effect: null, margin_se: null }),
      entry(1),
    ]);
    const [row] = panel.getAllByRole("listitem");
    expect(row).toHaveTextContent("includes 0, so the data do not show");
    expect(row).toHaveTextContent("—");
    expect(row).not.toHaveTextContent("standard errors");
    expect(panel.getByText(/totals above still include/)).toBeInTheDocument();
  });

  it("names every break-even, or says that there is none", async () => {
    const panel = await show([
      entry(0, { break_even: [num(-2, "x"), num(-1, "y")] }),
      entry(1, { break_even: [], gains_below: true, margin_se: null }),
    ]);
    const [two, none] = panel.getAllByRole("listitem");
    expect(two).toHaveTextContent("turns between gain and loss at elasticities of −2.00, −1.00");
    expect(none).toHaveTextContent("No reaction of volume changes this: it gains");
  });

  it("offers the numbers as a table", async () => {
    const panel = await show([entry(0), entry(1)]);
    await userEvent.setup().click(panel.getByRole("button", { name: /^Show as table/ }));
    expect(within(panel.getByRole("table")).getAllByRole("row")).toHaveLength(3);
  });

  it("is absent when no rate is changed", async () => {
    mockApi({ "/whatif/simulate": () => ({ ...simulate, robustness: [] }) });
    renderApp("/what-if");
    await screen.findByRole("heading", { name: "Forecast Fan Chart" });
    expect(screen.queryByRole("heading", { name: "Does the rate change hold up?" })).toBeNull();
  });
});

describe("the scale", () => {
  const rows = (breaks: number[]) =>
    robustnessRows({
      ...simulate,
      robustness: [entry(0, { break_even: breaks.map((b, i) => num(b, `${i}`)) })],
    });

  it("keeps a far break-even from squeezing the intervals", () => {
    const [from] = scaleDomain(rows([-200]));
    expect(from).toBeGreaterThan(-10);
    expect(scaleDomain(rows([-2.2]))[0]).toBeLessThan(-2.2);
  });

  it("alternates gain and loss from the first break-even, also outside of the axis", () => {
    const signs = (breaks: number[], below: boolean) =>
      stretches({ break_even: breaks.map((b) => num(b, "")), gains_below: below }, [-2, 0]).map(
        (s) => s.gains,
      );
    expect(signs([-1], false)).toEqual([false, true]);
    expect(signs([-5, -1], false)).toEqual([true, false]);
    expect(signs([], true)).toEqual([true]);
    expect(signs([5], true)).toEqual([true]);
  });
});
