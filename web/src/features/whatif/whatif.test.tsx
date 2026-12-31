import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MetaSchema, SimulateRequest, WhatIfResponse } from "@/api/types";
import { downloadReport, type Report } from "@/lib/excel";
import { percent, probability } from "@/lib/format";
import { valueWithId } from "@/state/appContext";
import openapi from "../../../../docs/openapi.json";
import { type Call, fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { fanOption, tornadoBars } from "./charts";
import { describeLevers, trackPosition } from "./LeverPanel";
import { robustnessRows } from "./RobustnessPanel";
import { outcomesOf } from "./ResultCards";
import { UNMEASURED_COVERAGE } from "./unmeasured";
import { DEBOUNCE_MS } from "./useLeverDraft";

vi.mock("@/lib/excel", { spy: true });

const { simulate, meta } = fixtures;
const [lever] = meta.whatif?.levers ?? [];
if (!lever) throw new Error("fixture without levers");
const key = meta.dimensions.find((d) => d.id === lever.by)?.values[0] ?? "";
const link = (value: number) =>
  `/what-if?levers=${encodeURIComponent(JSON.stringify({ [lever.id]: { [key]: value } }))}`;

const simulations = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/simulate"));
const leversOf = (call: Call | undefined) =>
  (JSON.parse(call?.init?.body as string) as SimulateRequest).levers;
const slider = () => screen.findByRole("slider", { name: `${lever.label}, ${key}` });
const wait = (ms: number) => act(() => new Promise((r) => setTimeout(r, ms)));

describe("what nothing checks", () => {
  it("stands next to the result, above the charts, and once", async () => {
    const message = "Demand does not react to capacity here.";
    mockApi({
      "/whatif/simulate": () => ({
        ...simulate,
        notices: [{ code: "capacity_keeps_demand", message, context: {} }, ...simulate.notices],
      }),
    });
    renderApp(link(0.05));
    const note = await screen.findByText(message);
    const chart = screen.getByRole("heading", { name: "Forecast Fan Chart" });
    expect(note.compareDocumentPosition(chart) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("leads from the interval to the page that checks such intervals on a known period", async () => {
    mockApi();
    renderApp(link(0.05));
    const to = await screen.findByRole("link", { name: /how such intervals held/ });
    expect(to.getAttribute("href")).toMatch(/^\/backtest/);
  });
});

describe("a change that is the same in every draw", () => {
  const sure = {
    ...simulate,
    profit: { ...simulate.profit, uncertain: false },
  } as WhatIfResponse;
  const card = (name: RegExp) => screen.findByRole("region", { name });

  it("has no probability and no interval, and the cards say why", async () => {
    mockApi({ "/whatif/simulate": () => sure });
    const user = userEvent.setup();
    renderApp(link(0.05));
    for (const name of [/^Probability Δ/, /^95% CI/]) {
      const shown = await card(name);
      expect(shown).toHaveTextContent("—every simulated year gives the same change");
      expect(within(shown).queryByRole("button")).toBeNull();
    }
    expect(screen.queryByText(/99\.9%|0\.1%/)).toBeNull();
    // The other outcome of the same answer does have a distribution.
    const group = screen.getByRole("radiogroup", { name: /^Outcome/ });
    await user.click(within(group).getAllByRole("radio")[0] as HTMLElement);
    expect(await card(/^Probability Δ/)).toHaveTextContent(/%share of simulated years/);
  });
});

describe("the error of the backtest", () => {
  const { backtest } = fixtures;
  const note = () => screen.findByRole("note", { name: "Backtest error" });
  const withError = (wape: number) => ({
    ...backtest,
    result: {
      ...backtest.result,
      profit: {
        ...backtest.result?.profit,
        wape: { value: wape, explain_key: "k" },
      },
    },
  });

  it("warns next to the result when it is above the target, with the number of the API", async () => {
    const calls = mockApi({ "/whatif/backtest": () => withError(0.4321) });
    renderApp(`${link(0.05)}&profile=shop`);
    const shown = await note();
    expect(shown).toHaveTextContent(/missed by 43\.2% over .+Do not plan on the exact amount/);
    expect(within(shown).getByRole("link", { name: "See the backtest" })).toHaveAttribute(
      "href",
      "/backtest?profile=shop",
    );
    const asked = calls.find((c) => c.url.pathname.endsWith("/backtest"));
    expect(asked?.url.searchParams.get("profile")).toBe("shop");
  });

  it("follows the outcome, and is a plain line when the error is within the target", async () => {
    mockApi({ "/whatif/backtest": () => withError(0.12) });
    renderApp(link(0.05));
    const shown = await note();
    expect(shown).toHaveTextContent("missed by 12.0%");
    expect(shown).not.toHaveTextContent("Do not plan");
  });

  it("is silent without a backtest", async () => {
    mockApi({
      "/whatif/backtest": () => ({
        ...backtest,
        status: "insufficient_history",
        result: null,
        horizon: null,
      }),
    });
    renderApp(link(0.05));
    await screen.findByRole("region", { name: /^Probability Δ/ });
    expect(screen.queryByRole("note", { name: "Backtest error" })).toBeNull();
  });
});

describe("levers", () => {
  it("send one request 200 ms after the last move and keep the value in the link", async () => {
    const calls = mockApi();
    const { router } = renderApp("/what-if");
    const input = await slider();
    await waitFor(() => {
      expect(simulations(calls)).toHaveLength(1);
    });
    for (const value of [0.01, 0.02, 0.03, 0.04, 0.05]) {
      fireEvent.change(input, { target: { value: String(value) } });
    }
    expect(input).toHaveValue("0.05"); // the slider itself does not wait
    await wait(DEBOUNCE_MS / 2);
    expect(simulations(calls)).toHaveLength(1);
    await waitFor(() => {
      expect(simulations(calls)).toHaveLength(2);
    });
    await wait(DEBOUNCE_MS * 1.5);
    expect(simulations(calls)).toHaveLength(2);
    expect(leversOf(simulations(calls)[1])).toEqual({ [lever.id]: { [key]: 0.05 } });
    expect(new URLSearchParams(router.state.location.search).get("levers")).toBe(
      JSON.stringify({ [lever.id]: { [key]: 0.05 } }),
    );
  });

  it("abort an outdated request", async () => {
    let first = true;
    const calls = mockApi({
      // The baseline answers; the first moved request hangs until it is aborted.
      "/whatif/simulate": (call) => {
        if (Object.keys(leversOf(call) ?? {}).length === 0 || !first) return simulate;
        first = false;
        return new Promise((_resolve, reject) => {
          call.init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("aborted", "AbortError"));
          });
        });
      },
    });
    renderApp("/what-if");
    const input = await slider();
    fireEvent.change(input, { target: { value: "0.05" } });
    await waitFor(() => {
      expect(simulations(calls)).toHaveLength(2);
    });
    fireEvent.change(input, { target: { value: "0.1" } });
    await waitFor(() => {
      expect(simulations(calls)).toHaveLength(3);
    });
    expect(simulations(calls)[1]?.init?.signal?.aborted).toBe(true);
    expect(simulations(calls)[2]?.init?.signal?.aborted).toBe(false);
  });

  it("take a typed negative percentage", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/what-if");
    await slider();
    const field = screen.getByRole("spinbutton", { name: `${lever.label}, ${key}, percent` });
    await user.clear(field);
    expect(field).toHaveValue(null);
    await user.type(field, "-5");
    expect(field).toHaveValue(-5);
    expect(await slider()).toHaveValue("-0.05");
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("levers")).toBe(
        JSON.stringify({ [lever.id]: { [key]: -0.05 } }),
      );
    });
    await user.clear(field);
    await user.tab();
    expect(field).toHaveValue(-5); // an empty field changes nothing
  });

  it("keep a moved lever on screen when the filter leaves it out", async () => {
    mockApi();
    const other = meta.dimensions.find((d) => d.id === lever.by)?.values[1] ?? "";
    const filters = encodeURIComponent(JSON.stringify({ [lever.by ?? ""]: [other] }));
    renderApp(`${link(0.05)}&filters=${filters}`);
    expect(await slider()).toHaveValue("0.05");
    expect(screen.getByText("Not in the selected filter: no effect.")).toBeInTheDocument();
  });

  it("start from the link and go back to the baseline", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    const { router } = renderApp(link(0.07));
    const input = await slider();
    expect(input).toHaveValue("0.07");
    expect(leversOf(simulations(calls)[0])).toEqual({ [lever.id]: { [key]: 0.07 } });
    await user.click(screen.getByRole("button", { name: "Reset to Baseline" }));
    expect(input).toHaveValue("0");
    await waitFor(() => {
      expect(router.state.location.search).not.toContain("levers");
    });
  });

  it("follow the browser's back button", async () => {
    mockApi();
    const { router } = renderApp(link(0.07));
    const input = await slider();
    await act(() => router.navigate(link(0.02)));
    expect(input).toHaveValue("0.02");
    await act(() => router.navigate(-1));
    expect(input).toHaveValue("0.07");
  });

  it("tag a lever that leaves an outcome alone", async () => {
    mockApi();
    renderApp("/what-if");
    await slider();
    const partial = (meta.whatif?.levers ?? []).filter((l) => l.affects.length === 1);
    expect(screen.getAllByText(/^Affects /)).toHaveLength(partial.length);
  });
});

describe("results", () => {
  const risky: WhatIfResponse = { ...simulate, extrapolation_risk: true };

  it("warn about extrapolation and never claim certainty", async () => {
    mockApi({ "/whatif/simulate": () => risky });
    renderApp(link(0.18));
    expect(await screen.findByText(/^Extrapolation:/)).toBeInTheDocument();
    const card = screen.getByRole("region", { name: /^Probability / });
    expect(within(card).queryByText("100.0%")).not.toBeInTheDocument();
  });

  it("claim nothing without levers", async () => {
    mockApi();
    renderApp("/what-if");
    expect(await screen.findByText("No levers moved.")).toBeInTheDocument();
    const card = screen.getByRole("region", { name: /^Probability / });
    expect(within(card).getByText("—")).toBeInTheDocument();
  });

  it("keep the old answer apart from the levers of the next one", async () => {
    let answers = 0;
    mockApi({
      // The baseline answers, the moved lever waits for ever.
      "/whatif/simulate": () => (answers++ === 0 ? simulate : new Promise(() => undefined)),
    });
    renderApp("/what-if");
    await screen.findByText("No levers moved.");
    fireEvent.change(await slider(), { target: { value: "0.05" } });
    // A loaded CI runner needs more than the default second to get here.
    expect(await screen.findByText("Updating…", {}, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByText("No levers moved.")).toBeInTheDocument();
  }, 15_000);

  it("do not answer for everything when the filter of a link is broken", async () => {
    mockApi();
    renderApp("/what-if?filters=%7Boops");
    expect(await screen.findByRole("alert")).toHaveTextContent("filter in this link");
    expect(screen.queryByRole("region", { name: /^Probability / })).not.toBeInTheDocument();
  });

  it("offer the numbers of the charts as tables", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp(link(0.18));
    await user.click(await screen.findByRole("button", { name: /^Show as table.*per month$/ }));
    const table = screen.getByRole("region", { name: /per month$/ });
    expect(within(table).getAllByRole("row")).toHaveLength(simulate.horizon.length + 1);
  });

  it("show the message of a rejected request and keep the levers usable", async () => {
    mockApi({
      "/whatif/simulate": () =>
        new Response(
          JSON.stringify({ code: "invalid_request", message: "out of range", trace_id: "t1" }),
          { status: 422 },
        ),
    });
    renderApp(link(0.9));
    expect(await screen.findByRole("alert")).toHaveTextContent("out of range");
    expect(screen.getByRole("button", { name: "Reset to Baseline" })).toBeEnabled();
  });
});

describe("saving a scenario", () => {
  it("takes a name as long as the API does", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp(link(0.05));
    const open = await screen.findByRole("button", { name: "Save Scenario As..." });
    await waitFor(() => {
      expect(open).toBeEnabled();
    });
    await user.click(open);
    const limit = openapi.components.schemas.ScenarioIn.properties.name.maxLength;
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveAttribute(
      "maxlength",
      String(limit),
    );
    expect(screen.getByRole("dialog")).toHaveTextContent(`Up to ${limit} characters`);
  });

  it("posts the levers under a name and explains a duplicate", async () => {
    let taken = true;
    const calls = mockApi({
      "/whatif/scenarios": ({ init }) => {
        if (init?.method !== "POST") return { scenarios: [] };
        if (!taken) return {};
        taken = false;
        return new Response(
          JSON.stringify({ code: "scenario_name_exists", message: "Name exists.", trace_id: "t" }),
          { status: 409 },
        );
      },
    });
    const user = userEvent.setup();
    renderApp(link(0.05));
    const open = await screen.findByRole("button", { name: "Save Scenario As..." });
    await waitFor(() => {
      expect(open).toBeEnabled();
    });
    await user.click(open);
    await user.type(screen.getByRole("textbox", { name: "Name" }), "Plan A");
    await user.click(screen.getByRole("button", { name: "Save scenario" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Name exists.");
    await user.click(screen.getByRole("button", { name: "Save scenario" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    const posts = calls.filter(
      (c) => c.init?.method === "POST" && /scenarios$/.test(c.url.pathname),
    );
    expect(JSON.parse(posts[0]?.init?.body as string)).toMatchObject({
      name: "Plan A",
      levers: { [lever.id]: { [key]: 0.05 } },
    });
  });

  const posted = (calls: Call[]) =>
    calls.filter((c) => c.init?.method === "POST" && c.url.pathname.endsWith("/scenarios"));

  it("sends one request for a double Enter", async () => {
    const calls = mockApi({
      "/whatif/scenarios": ({ init }) => (init?.method === "POST" ? {} : { scenarios: [] }),
    });
    const user = userEvent.setup();
    renderApp(link(0.05));
    const open = await screen.findByRole("button", { name: "Save Scenario As..." });
    await waitFor(() => {
      expect(open).toBeEnabled();
    });
    await user.click(open);
    const field = screen.getByRole("textbox", { name: "Name" });
    await user.type(field, "Plan A");
    // Both presses arrive before React draws the first one, so a disabled button cannot help.
    const form = field.closest("form");
    if (!form) throw new Error("no form");
    act(() => {
      form.requestSubmit();
      form.requestSubmit();
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(posted(calls)).toHaveLength(1);
  });

  it("waits for the answer of the levers on screen", async () => {
    let answers = 0;
    mockApi({
      "/whatif/simulate": () => (answers++ === 0 ? simulate : new Promise(() => undefined)),
    });
    renderApp(link(0.05));
    const open = await screen.findByRole("button", { name: "Save Scenario As..." });
    await waitFor(() => {
      expect(open).toBeEnabled();
    });
    fireEvent.change(await slider(), { target: { value: "0.1" } });
    // Past the pause of the draft: from here only the running request keeps the button off.
    await screen.findByText("Updating…", {}, { timeout: 5000 });
    await wait(DEBOUNCE_MS * 2);
    expect(open).toBeDisabled();
  }, 15_000);
});

describe("the track of a price lever", () => {
  it("places a value where the browser places the thumb", () => {
    expect(trackPosition(0, -0.3, 0.3)).toBe("calc(50% + 0px)");
    expect(trackPosition(-0.3, -0.3, 0.3)).toBe("calc(0% + 8px)");
    expect(trackPosition(0.3, -0.3, 0.3)).toBe("calc(100% + -8px)");
    // A range wider than the slider ends at the end of the track.
    expect(trackPosition(0.9, -0.3, 0.3)).toBe(trackPosition(0.3, -0.3, 0.3));
  });

  it("marks 0 % on every lever and the changes seen in history where the answer has them", async () => {
    mockApi();
    const [seen] = simulate.extrapolation;
    if (!seen) throw new Error("fixture without a range");
    const moved = { [seen.lever]: { [seen.key]: seen.value.value } };
    renderApp(`/what-if?levers=${encodeURIComponent(JSON.stringify(moved))}`);
    const input = await screen.findByRole("slider", { name: `${lever.label}, ${seen.key}` });
    const track = input.parentElement as HTMLElement;
    expect(within(track).getByTestId("zero-tick")).toHaveStyle({ left: "calc(50% + 0px)" });
    expect((await within(track).findByTestId("seen-range")).style.left).toBe(
      trackPosition(seen.range_low.value, lever.min, lever.max),
    );
    expect(screen.getAllByTestId("seen-range")).toHaveLength(simulate.extrapolation.length);
    expect(screen.getByText(/seen in history$/)).toBeInTheDocument();
  });
});

describe("the outcome in the link", () => {
  it("opens as the link says, follows a click, and forgets an unknown one", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp(`${link(0.05)}&outcome=revenue`);
    const group = await screen.findByRole("radiogroup", { name: /^Outcome/ });
    const [first, second] = within(group).getAllByRole("radio");
    expect(first).toBeChecked();
    await user.click(second as HTMLElement);
    expect(second).toBeChecked();
    expect(router.state.location.search).toContain("outcome=profit");
    await act(() => router.navigate(`${link(0.05)}&outcome=nonsense`));
    const again = await screen.findByRole("radiogroup", { name: /^Outcome/ });
    // The default of the page, as without the parameter.
    expect(within(again).getAllByRole("radio").at(-1)).toBeChecked();
  });
});

const labelsOf = (dimension: string) =>
  fixtures.meta.dimensions.find((d) => d.id === dimension)?.value_labels ?? {};

describe("levers in words", () => {
  it("names the value and keeps every digit the user has set", () => {
    const lever = meta.whatif?.levers.find((l) => l.by && Object.keys(labelsOf(l.by)).length > 0);
    const [id = "", name = ""] = Object.entries(labelsOf(lever?.by ?? ""))[0] ?? [];
    const levers = { [lever?.id ?? ""]: { [id]: 0.025 } };
    expect(describeLevers(meta, levers)).toBe(`${lever?.label ?? ""} ${name} +2.5%`);
    // Reports name the id as well.
    expect(describeLevers(meta, levers, valueWithId)).toContain(`${name} (${id}) +2.5%`);
    expect(describeLevers(meta, { [lever?.id ?? ""]: { [id]: -0.004 } })).toContain("−0.4%");
    expect(describeLevers(meta, {})).toBe("Baseline");
  });
});

describe("chart data", () => {
  it("orders the tornado by its reach and drops levers without effect", () => {
    const reach = (b: ReturnType<typeof tornadoBars>[number]) =>
      Math.max(Math.abs(b.low.value), Math.abs(b.high.value));
    const label = (_lever: string, key: string) => key;
    const profit = tornadoBars(simulate, "profit", label);
    const revenue = tornadoBars(simulate, "revenue", label);
    expect(profit.map(reach)).toEqual(profit.map(reach).sort((a, b) => b - a));
    expect(revenue.length).toBeLessThan(profit.length);
  });

  it("stacks each interval from its lower edge", () => {
    const option = fanOption(simulate, "profit", "x", true);
    const series = option.series as { name: string; data: number[] }[];
    const [low, width] = series;
    const point = simulate.fan_profit?.[1];
    expect((low?.data[1] ?? 0) + (width?.data[1] ?? 0)).toBeCloseTo(
      point?.level["0.975"]?.value ?? NaN,
      4,
    );
  });

  it("shows a probability only when a lever moved", () => {
    const tooltip = (moved: boolean) => {
      const option = fanOption(simulate, "profit", "x", moved).tooltip as {
        formatter: (p: { dataIndex: number }) => string;
      };
      return option.formatter({ dataIndex: 0 });
    };
    expect(tooltip(true)).toContain("P(Δ");
    expect(tooltip(false)).not.toContain("P(Δ");
  });

  it("bounds a simulated probability by the number of draws", () => {
    expect(probability(1, 1000)).toBe("> 99.9%");
    expect(probability(0, 1000)).toBe("< 0.1%");
    expect(probability(0.973, 1000)).toBe(percent(0.973));
  });
});

describe("price reactions the data do not show", () => {
  const [group = "", other = ""] = robustnessRows(simulate).map((r) => r.group);
  const cards = outcomesOf(simulate).length + 2;
  const answer = (unmeasured: WhatIfResponse["unmeasured"]) => () => ({ ...simulate, unmeasured });
  const banner = async () =>
    (await screen.findByText(/rests on/)).closest<HTMLElement>("[role=status]");
  const named: MetaSchema = {
    ...meta,
    dimensions: meta.dimensions.map((d) =>
      d.id === lever.by ? { ...d, value_labels: { [group]: "Alpha", [other]: "Beta" } } : d,
    ),
  };

  it("says that at least half of the price effect rests on them when it does", async () => {
    mockApi({ "/whatif/simulate": answer({ groups: [group], leading: true }) });
    renderApp(link(0.05));
    const note = await banner();
    expect(note).toHaveTextContent(
      `At least half of the price effect rests on ${group}: the data do not show how their demand reacts to the rate.`,
    );
    expect(note).toHaveTextContent(UNMEASURED_COVERAGE);
  });

  it("says what the interval does cover", () => {
    // The API draws the elasticity of these groups too, from its estimate and standard error.
    expect(UNMEASURED_COVERAGE).toBe(
      "The figures use an uncertain estimate: the interval covers chance in the data, not a systematic error.",
    );
  });

  it("says only part of the price effect when they are not leading", async () => {
    mockApi({ "/whatif/simulate": answer({ groups: [group], leading: false }) });
    renderApp(link(0.05));
    const note = await banner();
    expect(note).toHaveTextContent(`Part of the price effect rests on ${group}:`);
    expect(note).not.toHaveTextContent("At least half");
  });

  it("claims neither a share of the forecast nor an amount", async () => {
    mockApi({ "/whatif/simulate": answer({ groups: [group], leading: true }) });
    renderApp(link(0.05));
    const note = await banner();
    expect(note?.textContent).not.toMatch(/most|forecast|\d/i);
  });

  it("marks every card that rests on it and ties each mark to the banner", async () => {
    mockApi({ "/whatif/simulate": answer({ groups: [group], leading: true }) });
    renderApp(link(0.05));
    const note = await banner();
    const marks = screen.getAllByRole("note");
    expect(marks).toHaveLength(cards);
    for (const mark of marks) {
      expect(mark).toHaveAttribute("aria-describedby", note?.id);
      expect(mark).toHaveTextContent("Reaction not measured");
    }
  });

  it("names two groups in the words of the profile", async () => {
    mockApi({
      "/meta/schema": () => named,
      "/whatif/simulate": answer({ groups: [group, other], leading: false }),
    });
    renderApp(link(0.05));
    expect(await banner()).toHaveTextContent("rests on Alpha and Beta:");
  });

  it("moves focus to the break-even panel", async () => {
    mockApi({ "/whatif/simulate": answer({ groups: [group], leading: true }) });
    const user = userEvent.setup();
    renderApp(link(0.05));
    await banner();
    await user.click(screen.getByRole("link", { name: "See the break-even below" }));
    expect(document.activeElement?.id).toBe("robustness");
    expect(document.activeElement).toContainElement(
      screen.getByRole("heading", { name: "Does the rate change hold up?" }),
    );
  });

  it("is silent when the answer has no field, whatever the fixture says", async () => {
    mockApi({ "/whatif/simulate": answer(null) });
    renderApp(link(0.05));
    await screen.findByRole("region", { name: /^Probability / });
    expect(screen.getByRole("status", { name: "Unmeasured reactions" })).toBeEmptyDOMElement();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    expect(screen.queryByText(/rests on/)).not.toBeInTheDocument();
    expect(screen.queryByText(/measured/i, { selector: "main p, main span" })).toBeNull();
  });

  it("is silent when the field is absent", async () => {
    const without: WhatIfResponse = { ...simulate };
    delete without.unmeasured;
    mockApi({ "/whatif/simulate": () => without });
    renderApp(link(0.05));
    await screen.findByRole("region", { name: /^Probability / });
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("does not appear without moved levers", async () => {
    mockApi({ "/whatif/simulate": answer({ groups: [group], leading: true }) });
    renderApp("/what-if");
    await screen.findByText("No levers moved.");
    expect(screen.queryByText(/rests on/)).not.toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it("writes the same fact into the Excel report of the scenario", async () => {
    const download = vi.mocked(downloadReport).mockResolvedValue();
    mockApi({ "/whatif/simulate": answer({ groups: [group], leading: false }) });
    const user = userEvent.setup();
    renderApp(link(0.05));
    await user.click(await screen.findByRole("button", { name: /^Show as table.*per month$/ }));
    const table = screen.getByRole("region", { name: /per month$/ });
    const root = table.parentElement as HTMLElement;
    await user.click(within(root).getByRole("button", { name: "Export Excel" }));
    const report = download.mock.lastCall?.[0] as Report;
    const fact = report.facts.find(([name]) => name === "Not measured");
    expect(fact?.[1]).toContain(`Part of the price effect rests on ${group}:`);
    expect(fact?.[1]).toContain(UNMEASURED_COVERAGE);
  });

  it("leaves the Excel report alone when nothing is unmeasured", async () => {
    const download = vi.mocked(downloadReport).mockResolvedValue();
    mockApi({ "/whatif/simulate": answer(null) });
    const user = userEvent.setup();
    renderApp(link(0.05));
    await user.click(await screen.findByRole("button", { name: /^Show as table.*per month$/ }));
    const root = screen.getByRole("region", { name: /per month$/ }).parentElement as HTMLElement;
    await user.click(within(root).getByRole("button", { name: "Export Excel" }));
    const report = download.mock.lastCall?.[0] as Report;
    expect(report.facts.map(([name]) => name)).not.toContain("Not measured");
  });
});
