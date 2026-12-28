import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Backtest, BacktestResponse } from "@/api/types";
import { explainKeyOf } from "@/components/chart/Chart";
import type { ChartOption } from "@/components/chart/echarts";
import { byUnit, month, percent, period } from "@/lib/format";
import { metricLabel } from "@/state/appContext";
import { type Call, fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import { attributionBars, attributionOption, monthsOption, positionOf } from "./charts";

const { backtest, meta } = fixtures;
const { result } = backtest;
if (!result?.profit) throw new Error("fixture without a result with costs");
const { revenue, profit } = result;
const label = (o: { output: string }) => metricLabel(meta, o.output);
const money = (v: number, signed = false) => byUnit(v, "money", { compact: true, signed });
const plain = (text: string) => text.replace(/\u00a0/g, " ");
/** A panel has no name of its own: it is the section of its heading. */
const panelOf = async (title: string) =>
  (await screen.findByRole("heading", { name: title })).closest("section") as HTMLElement;
const asked = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/whatif/backtest"));

const answer = (change: (r: Backtest) => Backtest): (() => BacktestResponse) => {
  return () => ({ ...backtest, result: change(result) });
};
const insufficient = (message: string): BacktestResponse => ({
  ...backtest,
  status: "insufficient_history",
  message,
  result: null,
  notices: [],
});

type Formatter = (params: Record<string, unknown>) => string;
const formatterOf = (option: ChartOption): Formatter => {
  const tooltip = Array.isArray(option.tooltip) ? option.tooltip[0] : option.tooltip;
  return tooltip?.formatter as unknown as Formatter;
};
const rowsIn = (html: string) =>
  new DOMParser().parseFromString(html, "text/html").querySelectorAll("dt");

describe("the recorded answer", () => {
  it("has terms that add up from the forecast to the actual", () => {
    for (const o of [revenue, profit]) {
      const sum = o.terms.reduce((s, t) => s + t.value.value, 0);
      expect(o.predicted.value + sum).toBeCloseTo(o.actual.value, 0);
    }
  });
});

describe("Scenario Backtest page", () => {
  it("lets the API choose the horizon until the link names one", async () => {
    const calls = mockApi();
    renderApp("/backtest");
    const question = await screen.findByRole("region", { name: "Question" });
    // The question names the horizon once the API has answered with it.
    await screen.findByRole("region", { name: `Forecast, ${label(revenue)}` });
    const params = asked(calls)[0]?.url.searchParams;
    expect(params?.has("horizon_from")).toBe(false);
    expect(params?.has("horizon_to")).toBe(false);
    const { horizon } = backtest;
    if (!horizon) throw new Error("fixture without a horizon");
    expect(within(question).getByRole("heading")).toHaveTextContent(
      `of ${period(horizon.start, horizon.end)}, would the simulator have predicted the result?`,
    );
    expect(question).toHaveTextContent(period(result.base.start, result.base.end));
    expect(question).toHaveTextContent(period(result.training.start, result.training.end));
    expect(question).toHaveTextContent("has not seen the horizon");
  });

  it("shows forecast, actual, error and the other figures of the selected outcome", async () => {
    mockApi();
    renderApp("/backtest");
    const name = label(revenue);
    const card = async (title: string) =>
      within(await screen.findByRole("region", { name: title }));
    expect((await card(`Forecast, ${name}`)).getByRole("button")).toHaveTextContent(
      plain(money(revenue.predicted.value)),
    );
    expect((await card(`Actual, ${name}`)).getByRole("button")).toHaveTextContent(
      plain(money(revenue.actual.value)),
    );
    expect((await card("Error")).getAllByRole("button")[0]).toHaveTextContent(
      plain(money(revenue.error.value, true)),
    );
    expect(await card("WAPE")).toBeTruthy();
    const inside = await card("Months inside the 90 % interval");
    const [count, expected] = inside.getAllByRole("button");
    expect(count).toHaveTextContent(String(revenue.months_inside.value));
    // A count alone does not say whether it is good: the promised one stands next to it.
    expect(expected).toHaveTextContent(String(Math.round(revenue.months_expected.value)));
    expect(inside.getByText(`of ${revenue.months.length}`)).toBeVisible();
    // The number of months the cards count is the number the chart marks as inside.
    expect(revenue.months.filter((m) => m.inside)).toHaveLength(revenue.months_inside.value);
  });

  it("says in words which way the forecast leaned", async () => {
    mockApi();
    renderApp("/backtest");
    const bias = await screen.findByRole("region", { name: "Bias" });
    const bias_value = revenue.bias?.value ?? 0;
    expect(bias).toHaveTextContent(bias_value > 0 ? "too high" : "too low");
    expect(bias).toHaveTextContent(percent(Math.abs(bias_value)));
    expect(bias).not.toHaveTextContent("pp");
  });

  it("opens the explanation of a figure", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    renderApp("/backtest");
    const card = await screen.findByRole("region", { name: `Forecast, ${label(revenue)}` });
    await user.click(within(card).getByRole("button"));
    await screen.findByRole("dialog");
    expect(
      calls.some(
        (c) =>
          c.url.pathname ===
          `/api/v1/lineage/explain/${encodeURIComponent(revenue.predicted.explain_key)}`,
      ),
    ).toBe(true);
  });

  it("marks the months outside the interval with a shape and says so in the table", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/backtest");
    const outside = revenue.months.filter((m) => !m.inside);
    expect(outside.length).toBeGreaterThan(0);
    const option = monthsOption(revenue.months, "x");
    const scatter = (option.series as { type: string; symbol: string; data: unknown[] }[]).find(
      (s) => s.type === "scatter",
    );
    expect(scatter?.symbol).toBe("triangle");
    expect(scatter?.data).toHaveLength(outside.length);
    // Each miss points up or down, so the direction does not rest on colour either.
    const rotated = (scatter?.data as { symbolRotate: number }[]).map((d) => d.symbolRotate);
    expect(rotated).toEqual(outside.map((m) => (positionOf(m) === "below" ? 180 : 0)));

    await user.click(await screen.findByRole("button", { name: /^Show as table.*per month/ }));
    const table = screen.getByRole("region", { name: /per month, forecast and actual/ });
    expect(within(table).getAllByRole("row")).toHaveLength(revenue.months.length + 1);
    expect(within(table).getAllByText(/^[▲▼] (Above|Below) the interval$/)).toHaveLength(
      outside.length,
    );
  });

  it("says that the value axis does not start at zero", async () => {
    mockApi();
    renderApp("/backtest");
    const panel = await panelOf("Predicted vs Actual");
    expect(panel).toHaveTextContent("does not start at zero");
    const option = monthsOption(revenue.months, "x");
    expect((option.yAxis as { scale: boolean }).scale).toBe(true);
  });

  it("draws the attribution from the forecast through the terms to the actual", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/backtest");
    const bars = attributionBars(revenue);
    expect(bars.map((b) => b.label)).toEqual([
      "Forecast",
      ...revenue.terms.map((t) => t.label),
      "Actual",
    ]);
    expect(bars.map((b) => b.explainKey)).toEqual([
      revenue.predicted.explain_key,
      ...revenue.terms.map((t) => t.value.explain_key),
      revenue.actual.explain_key,
    ]);
    // The bars meet: each step starts where the previous one stopped, and ends at the actual.
    expect(bars.at(-1)?.to).toBeCloseTo(revenue.actual.value, 0);
    expect(bars.at(-2)?.to).toBeCloseTo(revenue.actual.value, 0);

    const option = attributionOption(revenue);
    const series = option.series as { data: { explainKey: string }[] }[];
    const keys = series[0]?.data.map((d) => d.explainKey);
    expect(keys).toEqual(bars.map((b) => b.explainKey));
    // The click of the chart reads the key of the data item.
    expect(explainKeyOf({ data: series[0]?.data[1] } as never)).toBe(bars[1]?.explainKey);

    await user.click(
      await screen.findByRole("button", { name: /^Show as table.*terms of the error/ }),
    );
    const table = screen.getByRole("region", { name: /^Forecast, the terms of the error/ });
    expect(within(table).getAllByRole("row")).toHaveLength(bars.length + 1);
  });

  it("leaves entry and exit out of the bars when it is zero and keeps it when it is not", () => {
    const withTerm = (value: number) => ({
      ...revenue,
      terms: [
        ...revenue.terms,
        {
          id: "entry_exit" as const,
          label: "Entry and exit",
          value: { value, explain_key: "k" },
        },
      ],
    });
    expect(attributionBars(withTerm(0))).toHaveLength(revenue.terms.length + 2);
    expect(attributionBars(withTerm(5)).map((b) => b.label)).toContain("Entry and exit");
  });

  it("warns about the residual only when it is not zero", async () => {
    mockApi();
    const { unmount } = renderApp("/backtest");
    await panelOf("Error Attribution");
    expect(screen.queryByText(/of the error unexplained/)).not.toBeInTheDocument();
    unmount();

    mockApi({
      "/whatif/backtest": answer((r) => ({
        ...r,
        revenue: { ...r.revenue, residual: { ...r.revenue.residual, value: 1500 } },
      })),
    });
    renderApp("/backtest");
    expect(await screen.findByText(/of the error unexplained/)).toBeVisible();
  });

  it("switches between the outcomes", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/backtest");
    const group = await screen.findByRole("radiogroup", { name: /^Outcome/ });
    expect(within(group).getAllByRole("radio")).toHaveLength(2);
    await user.click(within(group).getByRole("radio", { name: label(profit) }));
    // The link keeps the choice, so it opens the same view for somebody else.
    expect(router.state.location.search).toContain(`outcome=${profit.output}`);
    const card = await screen.findByRole("region", { name: `Forecast, ${label(profit)}` });
    expect(card).toHaveTextContent(plain(money(profit.predicted.value)));
    expect(
      screen.getByRole("img", { name: new RegExp(`^Forecast, the terms.* ${label(profit)}`) }),
    ).toBeInTheDocument();
    const panel = await panelOf("Predicted vs Actual");
    expect(panel).toHaveTextContent(label(profit));
  });

  it("has one outcome and no switch for a profile without costs", async () => {
    mockApi({ "/whatif/backtest": answer((r) => ({ ...r, profit: null })) });
    renderApp("/backtest");
    await screen.findByRole("region", { name: `Forecast, ${label(revenue)}` });
    expect(screen.queryByRole("radiogroup", { name: /^Outcome/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: `Forecast, ${label(profit)}` })).toBeNull();
  });

  it("lists the replayed levers with what is outside the slider or extrapolated", async () => {
    mockApi();
    renderApp("/backtest");
    const panel = await panelOf("Replayed levers");
    expect(within(panel).getAllByRole("row")).toHaveLength(result.levers.length + 1);
    expect(within(panel).queryAllByText("Extrapolated")).toHaveLength(
      result.levers.filter((l) => l.extrapolated).length,
    );
    expect(within(panel).queryAllByText("Outside the slider range")).toHaveLength(
      result.levers.filter((l) => l.outside_slider).length,
    );
  });

  it("marks groups whose elasticity is not measured as not reliable", async () => {
    mockApi();
    renderApp("/backtest");
    const panel = await panelOf("Elasticities before the horizon and in hindsight");
    const flagged = result.elasticity.filter((e) => e.unmeasured);
    expect(flagged.length).toBeGreaterThan(0);
    expect(within(panel).getAllByRole("row")).toHaveLength(result.elasticity.length + 1);
    expect(within(panel).getAllByText("Not reliable")).toHaveLength(flagged.length);
    const groups = await panelOf("By group");
    expect(within(groups).getAllByRole("row")).toHaveLength(result.groups.length + 1);
    expect(within(groups).getAllByText("Not reliable")).toHaveLength(
      result.groups.filter((g) => result.unmeasured.includes(g.group)).length,
    );
  });

  it("shows the notices of the API", async () => {
    mockApi();
    renderApp("/backtest");
    for (const n of backtest.notices.filter((x) => x.code !== "frozen_cost_rates")) {
      expect(await screen.findByText(n.message)).toBeVisible();
    }
  });

  it("names the frozen cost rates next to the error of the outcome that has them", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/backtest");
    await screen.findByRole("region", { name: "WAPE" });
    expect(screen.queryByText(/keeps the cost rates of the base/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: metricLabel(meta, "profit") }));
    const note = await screen.findByText(/keeps the cost rates of the base/);
    const rates = profit.terms.find((t) => t.id === "cost_drift");
    expect(note).toHaveTextContent(plain(money(rates?.value.value ?? NaN, true)));
    expect(note).toHaveTextContent(plain(money(profit.error.value, true)));
    // Next to the cards, above the charts.
    const chart = screen.getByRole("heading", { name: "Predicted vs Actual" });
    expect(note.compareDocumentPosition(chart) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("says that the season is part of the volume when the base is not the same months", async () => {
    mockApi({ "/whatif/backtest": answer((r) => ({ ...r, season_matched: false })) });
    renderApp("/backtest");
    expect(await screen.findByText(/the season counts as part of the volume/)).toBeVisible();
    expect(screen.getByRole("region", { name: "Question" })).toHaveTextContent(
      "the months right before the horizon",
    );
  });

  it("says that the data are synthetic only when the profile says so", async () => {
    mockApi();
    const { unmount } = renderApp("/backtest");
    expect(await screen.findByText(/tests the method, not a market/)).toBeVisible();
    unmount();
    const real = {
      ...meta,
      profile: { ...meta.profile, data_label: "Real data" },
    };
    mockApi({ "/meta/schema": () => real });
    renderApp("/backtest");
    await screen.findByRole("region", { name: "Question" });
    expect(screen.queryByText(/tests the method, not a market/)).not.toBeInTheDocument();
  });

  it("speaks of capacity only where the data set has one", async () => {
    mockApi();
    const { unmount } = renderApp("/backtest");
    const question = () => screen.findByRole("region", { name: "Question" });
    expect(await question()).toHaveTextContent(/did to prices and capacity\./);
    unmount();
    const capabilities = { ...meta.capabilities, capacity_cap: false };
    mockApi({ "/meta/schema": () => ({ ...meta, capabilities }) });
    renderApp("/backtest");
    expect(await question()).toHaveTextContent(/Had we known the prices of .* did to prices\./);
  });

  it("does not grade the model", async () => {
    mockApi();
    renderApp("/backtest");
    await screen.findByRole("region", { name: "Question" });
    expect(screen.getByRole("main")).not.toHaveTextContent(
      /\b(good|bad|poor|accurate|passes|fails)\b/i,
    );
  });

  describe("without enough history", () => {
    it("is a calm state with the message of the API", async () => {
      const message = "There are fewer than 4 complete months of data.";
      mockApi({ "/whatif/backtest": () => insufficient(message) });
      renderApp("/backtest");
      const state = await screen.findByRole("status", { name: "Not enough history" });
      expect(state).toHaveTextContent(message);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.queryByRole("heading", { name: "Predicted vs Actual" })).toBeNull();
      expect(screen.getByRole("region", { name: "Horizon" })).toBeVisible();
    });
  });

  describe("horizon", () => {
    it("is in the link and in the request", async () => {
      const calls = mockApi();
      renderApp("/backtest?backtest_from=2025-03-01&backtest_to=2025-07-01");
      await screen.findByRole("region", { name: "Question" });
      const params = asked(calls)[0]?.url.searchParams;
      expect(params?.get("horizon_from")).toBe("2025-03-01");
      expect(params?.get("horizon_to")).toBe("2025-07-01");
      expect(
        screen.getByRole("combobox", { name: `First month: ${month("2025-03-01")}` }),
      ).toBeVisible();
      expect(
        screen.getByRole("combobox", { name: `Last month: ${month("2025-06-01")}` }),
      ).toBeVisible();
    });

    it("is picked in whole months and stored half-open", async () => {
      const calls = mockApi();
      const user = userEvent.setup();
      const { router } = renderApp("/backtest");
      await screen.findByRole("region", { name: "Question" });
      await choose(user, "First month", month("2025-02-01"));
      await choose(user, "Last month", month("2025-05-01"));
      await user.click(screen.getByRole("button", { name: "Apply horizon" }));
      await waitFor(() => {
        expect(asked(calls).at(-1)?.url.searchParams.get("horizon_to")).toBe("2025-06-01");
      });
      const link = new URLSearchParams(router.state.location.search);
      expect(link.get("backtest_from")).toBe("2025-02-01");
      expect(link.get("backtest_to")).toBe("2025-06-01");
      expect(asked(calls).at(-1)?.url.searchParams.get("horizon_from")).toBe("2025-02-01");
    });

    it("refuses more than twelve months and an end before the start without asking the API", async () => {
      const calls = mockApi();
      const user = userEvent.setup();
      renderApp("/backtest");
      await screen.findByRole("region", { name: "Question" });
      const before = asked(calls).length;
      await choose(user, "First month", month(meta.data_span.first_month));
      await choose(user, "Last month", month(meta.data_span.last_month));
      await user.click(screen.getByRole("button", { name: "Apply horizon" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("at most 12 months");
      await choose(user, "First month", month(meta.data_span.last_month));
      await choose(user, "Last month", month(meta.data_span.first_month));
      await user.click(screen.getByRole("button", { name: "Apply horizon" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("cannot come before");
      expect(asked(calls)).toHaveLength(before);
    });

    it("shows an error of the API readably and leads back to the default", async () => {
      const calls = mockApi({
        "/whatif/backtest": ({ url }) =>
          url.searchParams.has("horizon_from")
            ? new Response(
                JSON.stringify({
                  code: "invalid_horizon",
                  message: "A horizon has whole months, at most 12.",
                  trace_id: "t-1",
                }),
                { status: 422 },
              )
            : backtest,
      });
      const user = userEvent.setup();
      const { router } = renderApp("/backtest?backtest_from=2025-02-10&backtest_to=2025-09-01");
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("A horizon has whole months, at most 12.");
      expect(alert).toHaveTextContent("invalid_horizon");
      await user.click(screen.getByRole("button", { name: "Back to the default horizon" }));
      await screen.findByRole("region", { name: `Forecast, ${label(revenue)}` });
      expect(router.state.location.search).not.toContain("backtest_");
      expect(asked(calls).at(-1)?.url.searchParams.has("horizon_from")).toBe(false);
    });
  });

  describe("filters and profile", () => {
    it("passes the filters of the link", async () => {
      const calls = mockApi();
      const filters = JSON.stringify({
        [meta.dimensions[0]?.id ?? ""]: [meta.dimensions[0]?.values[0]],
      });
      renderApp(`/backtest?filters=${encodeURIComponent(filters)}`);
      await screen.findByRole("region", { name: "Question" });
      expect(asked(calls)[0]?.url.searchParams.get("filters")).toBe(filters);
    });

    it("is closed on a profile without the simulator, with the reason of the profile", async () => {
      const note = "The shop changes its prices too rarely.";
      const calls = mockApi({
        "/meta/schema": () => ({
          ...meta,
          profile: { id: "shop", label: "Corner shop", data_label: "Real data" },
          whatif: null,
          capabilities: { ...meta.capabilities, whatif: false, whatif_note: note },
        }),
      });
      renderApp("/backtest?profile=shop");
      // The first main is the loading one; the page is the main that replaces it.
      expect(
        await screen.findByRole("heading", {
          name: "Scenario Backtest is not available for Corner shop",
        }),
      ).toBeVisible();
      const main = within(screen.getByRole("main"));
      expect(main.getByText(note)).toBeVisible();
      expect(asked(calls)).toHaveLength(0);
    });
  });
});

describe("tooltips", () => {
  const shaped = (html: string) => {
    expect(rowsIn(html).length).toBeGreaterThanOrEqual(2);
    expect(rowsIn(html).length).toBeLessThanOrEqual(5);
    expect(html).toContain("font-semibold");
  };

  it("have a heading and two to five figures for every month", () => {
    const format = formatterOf(monthsOption(revenue.months, label(revenue)));
    revenue.months.forEach((m, dataIndex) => {
      const html = format({ dataIndex, seriesName: "Forecast" });
      shaped(html);
      expect(html).toContain(month(m.month));
    });
  });

  it("read the month from the forecast series, not from the scatter of the misses", () => {
    const format = formatterOf(monthsOption(revenue.months, "x"));
    const missed = revenue.months.findIndex((m) => !m.inside);
    const list = [
      { seriesName: "Actual outside the interval", dataIndex: 0 },
      { seriesName: "Forecast", dataIndex: missed },
    ];
    expect(format(list as never)).toContain(month(revenue.months[missed]?.month ?? ""));
  });

  it("have a heading and figures for every bar of the attribution", () => {
    const option = attributionOption(revenue);
    const format = formatterOf(option);
    attributionBars(revenue).forEach((_, dataIndex) => {
      shaped(format({ dataIndex }));
    });
  });
});
