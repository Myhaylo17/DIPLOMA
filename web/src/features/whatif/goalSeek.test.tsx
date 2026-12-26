/** Goal seek on `/what-if` (ADR-0024), on answers recorded from the API. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import type { GoalSeekRequest, GoalSeekResponse } from "@/api/types";
import { exactPercent, money as moneyText, percent } from "@/lib/format";
import { metricLabel } from "@/state/appContext";
import { type Call, fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import { defaultLever, goalRequest, isExtrapolated, parseAmount, sameRequest } from "./goalSeek";
import { axisName, axisOptions, encodeAxis } from "./surface";

const { goalSeek, meta, simulate } = fixtures;
const { solved, extrapolated, unreachable, unmeasured, unsupported, no_effect } = goalSeek;
const off = goalSeek.elasticity_off;
const nameOf = ({ request }: { request: GoalSeekRequest }) =>
  axisName(meta, request.lever, request.key);
const revenue = metricLabel(meta, "revenue");
const profit = metricLabel(meta, "profit");
/** `toHaveTextContent` turns the fixed spaces of the page into plain ones. */
const money = (value: number) =>
  moneyText(value, { compact: true, signed: true }).replace(/\u00a0/g, " ");
const step = solved.response.value_on_step?.value ?? NaN;

const panel = async () =>
  within(
    (await screen.findByRole("heading", { name: /^Goal Seek/ })).closest("section") as HTMLElement,
  );
const asked = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/goal-seek"));
const bodyOf = (call: Call | undefined) =>
  JSON.parse(call?.init?.body as string) as GoalSeekRequest;
const answer = (response: GoalSeekResponse) => ({ "/whatif/goal-seek": () => response });

/** Fills the form in and presses the button. */
async function seek(user: UserEvent, lever: string, amount: string) {
  await choose(user, "Lever", lever);
  const p = await panel();
  await user.clear(p.getByRole("spinbutton", { name: "Change by" }));
  await user.type(p.getByRole("spinbutton", { name: "Change by" }), amount);
  await user.click(p.getByRole("button", { name: "Find the value" }));
  return p;
}
const field = (p: Awaited<ReturnType<typeof panel>>) =>
  p.getByRole("spinbutton", { name: "Change by" });

describe("the request", () => {
  const goal = {
    metric: "revenue",
    axis: { lever: "a", key: "k" },
    amount: 2.3,
    unit: "percent",
  } as const;
  const scene = {
    levers: { a: { k: 0.1, m: 0.2 }, b: { x: 0 } },
    filters: {},
    useElasticity: true,
  };

  it("holds the scenario without the searched value and without zeros", () => {
    expect(goalRequest(goal, scene)).toEqual({
      metric: "revenue",
      lever: "a",
      key: "k",
      target_delta_pct: 0.023,
      levers: { a: { m: 0.2 } },
      filters: {},
      use_elasticity: true,
    });
    expect(goalRequest({ ...goal, unit: "money" }, scene)).toMatchObject({ target_delta: 2.3 });
    expect(goalRequest({ ...goal, unit: "money" }, scene)).not.toHaveProperty("target_delta_pct");
  });

  it("is the same whatever stands on the searched slider, and another one for anything else", () => {
    const base = goalRequest(goal, scene);
    const moved = (levers: Record<string, Record<string, number>>) =>
      goalRequest(goal, { ...scene, levers });
    expect(sameRequest(base, moved({ b: {}, a: { m: 0.2, k: 0.3 } }))).toBe(true);
    expect(sameRequest(base, moved({ a: { m: 0.21 } }))).toBe(false);
    expect(sameRequest(base, goalRequest(goal, { ...scene, filters: { d: ["x"] } }))).toBe(false);
    expect(sameRequest(base, goalRequest(goal, { ...scene, useElasticity: false }))).toBe(false);
    expect(sameRequest(base, null)).toBe(false);
  });

  it("reads numbers and nothing else", () => {
    expect(["", " ", "-", "2", "-1.5", "1e999"].map(parseAmount)).toEqual([
      null,
      null,
      null,
      2,
      -1.5,
      null,
    ]);
  });

  it("starts with the strongest lever that the API does not mark", () => {
    const options = axisOptions(meta, {});
    const start = defaultLever(options, simulate, "revenue");
    const row = simulate.tornado.find((r) => r.lever === start?.lever && r.key === start.key);
    expect(row?.unmeasured).toBe(false);
    const all = { ...simulate, tornado: simulate.tornado.map((r) => ({ ...r, unmeasured: true })) };
    expect(defaultLever(options, all, "revenue")).toBe(options[0]);
  });

  it("knows a slider step outside the range that holds the exact value", () => {
    expect(isExtrapolated(solved.response)).toBe(false);
    expect(isExtrapolated(extrapolated.response)).toBe(true);
    const low = solved.response.observed_low?.value ?? NaN;
    const beyond = { value: low - 0.001, explain_key: "x" };
    expect(isExtrapolated({ ...solved.response, value_on_step: beyond })).toBe(true);
    expect(isExtrapolated(no_effect.response)).toBe(false);
  });
});

describe("the form", () => {
  it("offers the levers of the metadata and names the target in the title", async () => {
    const user = userEvent.setup();
    mockApi();
    renderApp("/what-if");
    const p = await panel();
    expect(p.getByRole("heading", { name: `Goal Seek (Target ${revenue})` })).toBeVisible();
    await user.click(p.getByRole("combobox", { name: /^Lever/ }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(
      axisOptions(meta, {}).map((o) => o.label),
    );
    await user.keyboard("{Escape}");
    await choose(user, "Target", profit);
    expect(p.getByRole("heading", { name: `Goal Seek (Target ${profit})` })).toBeVisible();
  });

  it("asks only when the button is used, with the scenario on screen", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    const other = axisOptions(meta, {}).find((o) => o.lever !== solved.request.lever);
    if (!other) throw new Error("fixture with one lever");
    const levers = { [other.lever]: { [other.key]: 0.1 }, [solved.request.lever]: { x: 0 } };
    renderApp(`/what-if?elasticity=0&levers=${encodeURIComponent(JSON.stringify(levers))}`);
    await choose(user, "Lever", nameOf(solved));
    const p = await panel();
    await user.type(field(p), "0.5");
    expect(asked(calls)).toHaveLength(0);
    await user.keyboard("{Enter}");
    await p.findByText("Found");
    expect(asked(calls)).toHaveLength(1);
    expect(bodyOf(asked(calls)[0])).toEqual({
      ...solved.request,
      metric: "revenue",
      levers: { [other.lever]: { [other.key]: 0.1 } },
      filters: {},
      use_elasticity: false,
    });
    // The same question again needs no second request.
    await user.click(p.getByRole("button", { name: "Find the value" }));
    expect(asked(calls)).toHaveLength(1);
  });

  it("asks for an amount of money in the currency of the profile", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    renderApp("/what-if");
    const p = await panel();
    await user.click(p.getByRole("radio", { name: meta.currency.symbol }));
    await user.type(field(p), "-250000");
    await user.click(p.getByRole("button", { name: "Find the value" }));
    await p.findByText("Found");
    expect(bodyOf(asked(calls)[0])).toMatchObject({ target_delta: -250000 });
    expect(bodyOf(asked(calls)[0])).not.toHaveProperty("target_delta_pct");
  });

  it("wants a number first and says so at the field", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    renderApp("/what-if");
    const p = await panel();
    await user.click(p.getByRole("button", { name: "Find the value" }));
    expect(p.getByRole("alert")).toHaveTextContent("Enter the change you want as a number.");
    expect(field(p)).toHaveFocus();
    expect(field(p)).toBeInvalid();
    expect(field(p)).toHaveAccessibleDescription(/as a number/);
    await user.type(field(p), "1");
    expect(p.queryByRole("alert")).toBeNull();
    expect(asked(calls)).toHaveLength(0);
  });
});

describe("a solved search", () => {
  it("gives the exact value, the slider step and what it gives, each with its key", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    renderApp("/what-if");
    const p = await seek(user, nameOf(solved), "0.5");
    const { value, target, achieved_on_step, cells, cells_capped } = solved.response;
    const figure = async (name: RegExp) => p.findByRole("button", { name });
    expect(await figure(/^Exact lever value/)).toHaveTextContent(
      percent(value?.value ?? NaN, { signed: true, digits: 2 }),
    );
    expect(await figure(/^Nearest slider step/)).toHaveTextContent(
      exactPercent(step, { signed: true }),
    );
    expect(await figure(/^Target Δ/)).toHaveTextContent(money(target?.value ?? NaN));
    expect(await figure(/on that step/)).toHaveTextContent(money(achieved_on_step?.value ?? NaN));
    expect(await figure(/^Segment-months at the ceiling/)).toHaveTextContent(
      String(cells_capped?.value),
    );
    expect(await figure(/^Segment-months of the lever/)).toHaveTextContent(String(cells?.value));
    expect(p.getByText(/Inside the changes seen in history/)).toBeInTheDocument();
    expect(p.queryByText(/Extrapolation/)).toBeNull();
    expect(p.getByText(/point estimate; its interval appears/)).toBeInTheDocument();

    await user.click(await figure(/^Exact lever value/));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    const explained = calls.find((c) => c.url.pathname.includes("/lineage/explain/"));
    expect(decodeURIComponent(explained?.url.pathname.split("/").at(-1) ?? "")).toBe(
      value?.explain_key,
    );
  });

  it("applies the slider step through the sliders, and the simulation runs for it", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    const { router } = renderApp("/what-if");
    const p = await seek(user, nameOf(solved), "0.5");
    await user.click(await p.findByRole("button", { name: "Apply to sliders" }));
    expect(p.getByText(/^The sliders stand at this answer/)).toHaveAttribute("role", "status");
    expect(p.getByRole("button", { name: "Apply to sliders" })).toHaveFocus();
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("levers")).toBe(
        JSON.stringify(solved.response.levers_on_step),
      );
    });
    await waitFor(() => {
      const last = calls.filter((c) => c.url.pathname.endsWith("/simulate")).at(-1);
      expect(JSON.parse(last?.init?.body as string)).toMatchObject({
        levers: solved.response.levers_on_step,
      });
    });
    // Its own value on the slider does not make the answer another one.
    expect(p.queryByText("Outdated")).toBeNull();
    expect(asked(calls)).toHaveLength(1);
  });

  it("warns in the language of the banner when it lies outside the changes seen", async () => {
    const user = userEvent.setup();
    mockApi(answer(extrapolated.response));
    renderApp("/what-if");
    const p = await seek(user, nameOf(extrapolated), "1");
    expect(await p.findByText(/Extrapolation: outside the changes/)).toBeInTheDocument();
    const { observed_low: low, notices } = extrapolated.response;
    expect(p.getByRole("button", { name: /^Lowest seen change/ })).toHaveTextContent(
      percent(low?.value ?? NaN, { signed: true }),
    );
    // The box says it with the numbers; the notice would say it a second time.
    const [risk] = notices.filter((n) => n.code === "extrapolation_risk");
    expect(p.queryByText(risk?.message ?? "none")).toBeNull();
    expect(p.getByRole("button", { name: "Apply to sliders" })).toBeEnabled();
  });

  it("says nothing about the changes seen when demand does not follow the price", async () => {
    const user = userEvent.setup();
    mockApi(answer(off.response));
    renderApp("/what-if?elasticity=0");
    const p = await seek(user, nameOf(off), "1");
    const [notice] = off.response.notices;
    expect(await p.findByText(notice?.message ?? "none")).toBeInTheDocument();
    expect(p.queryByText(/seen in history/i)).toBeNull();
    expect(p.queryByText(/Extrapolation/)).toBeNull();
    expect(p.getByRole("button", { name: "Apply to sliders" })).toBeEnabled();
  });

  it("shows the notices of the answer", async () => {
    const user = userEvent.setup();
    const message = "The other levers stay in force here.";
    mockApi(
      answer({
        ...solved.response,
        notices: [{ code: "other_levers_in_force", message, context: {} }],
      }),
    );
    renderApp("/what-if");
    const p = await seek(user, nameOf(solved), "0.5");
    expect(await p.findByText(message)).toBeInTheDocument();
  });
});

describe("an answer to another question", () => {
  const outdated = async (p: Awaited<ReturnType<typeof panel>>) => {
    expect(await p.findByText("Outdated")).toBeInTheDocument();
    expect(p.queryByRole("button", { name: "Apply to sliders" })).toBeNull();
  };
  const fresh = (p: Awaited<ReturnType<typeof panel>>) => {
    expect(p.queryByText("Outdated")).toBeNull();
    expect(p.getByRole("button", { name: "Apply to sliders" })).toBeEnabled();
  };

  it("cannot be applied after the inputs changed, until they are back", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    renderApp("/what-if");
    const p = await seek(user, nameOf(solved), "0.5");
    await p.findByText("Found");
    await user.type(field(p), "5");
    await outdated(p);
    await user.keyboard("{Backspace}");
    fresh(p);
    await user.click(p.getByRole("radio", { name: meta.currency.symbol }));
    await outdated(p);
    await user.click(p.getByRole("radio", { name: "%" }));
    fresh(p);
    await user.clear(field(p));
    await outdated(p);
    expect(asked(calls)).toHaveLength(1);
  });

  it("cannot be applied after another slider, the filter or the switch moved", async () => {
    const user = userEvent.setup();
    mockApi();
    const { router } = renderApp("/what-if");
    const p = await seek(user, nameOf(solved), "0.5");
    await p.findByText("Found");
    const own = await screen.findByRole("slider", {
      name: nameOf(solved).replace(` ${solved.request.key}`, `, ${solved.request.key}`),
    });
    const other = screen.getAllByRole("slider").find((s) => s !== own) as HTMLElement;
    fireEvent.change(own, { target: { value: "0.05" } });
    fresh(p);
    fireEvent.change(other, { target: { value: "0.05" } });
    await outdated(p);
    fireEvent.change(other, { target: { value: "0" } });
    fresh(p);
    await user.click(screen.getByRole("switch"));
    await outdated(p);
    await user.click(screen.getByRole("switch"));
    fresh(p);
    const search = new URLSearchParams(router.state.location.search);
    const [dimension] = meta.dimensions;
    search.set("filters", JSON.stringify({ [dimension?.id ?? ""]: [solved.request.key] }));
    await router.navigate(`/what-if?${search.toString()}`);
    await outdated(p);
  });
});

describe("without a value", () => {
  it("says how far the lever reaches and where", async () => {
    const user = userEvent.setup();
    mockApi(answer(unreachable.response));
    renderApp("/what-if");
    const p = await seek(user, nameOf(unreachable), "50");
    expect(await p.findByText("Out of reach")).toBeInTheDocument();
    const { reachable_low, reachable_high_at, message } = unreachable.response;
    expect(p.getByText(message)).toBeInTheDocument();
    expect(p.getByRole("button", { name: /^Smallest Δ/ })).toHaveTextContent(
      money(reachable_low?.value ?? NaN),
    );
    expect(p.getByRole("button", { name: /^Lever value of the largest/ })).toHaveTextContent(
      percent(reachable_high_at?.value ?? NaN, { signed: true, digits: 2 }),
    );
    expect(p.queryByRole("button", { name: "Apply to sliders" })).toBeNull();
  });

  it.each([
    ["an unmeasured reaction", unmeasured],
    ["a target the model cannot forecast", unsupported],
    ["a lever without effect", no_effect],
  ])("explains %s and does not call it an error", async (_name, { request, response }) => {
    const user = userEvent.setup();
    const calls = mockApi(answer(response));
    renderApp("/what-if");
    if (request.metric) await choose(user, "Target", metricLabel(meta, request.metric));
    const p = await seek(user, nameOf({ request }), "0.5");
    expect(await p.findByText("No answer")).toBeInTheDocument();
    expect(p.getByText(response.message)).toBeInTheDocument();
    expect(p.queryByRole("alert")).toBeNull();
    // No figure: for another metric the API has neither a target nor a baseline.
    expect(p.queryByRole("button", { name: /Explain this number/ })).toBeNull();
    expect(p.queryByRole("button", { name: "Apply to sliders" })).toBeNull();
    expect(bodyOf(asked(calls)[0])).toMatchObject(request);
  });

  it("shows a rejected request in place and can ask again", async () => {
    const user = userEvent.setup();
    let status = 422;
    const calls = mockApi({
      "/whatif/goal-seek": () =>
        status === 200
          ? solved.response
          : new Response(
              JSON.stringify({ code: "invalid_request", message: "Not finite.", trace_id: "t" }),
              { status },
            ),
    });
    renderApp("/what-if");
    const p = await seek(user, nameOf(solved), "1");
    expect(await p.findByRole("alert")).toHaveTextContent("Not finite.");
    expect(p.queryByRole("button", { name: "Apply to sliders" })).toBeNull();
    status = 200;
    await user.click(p.getByRole("button", { name: "Find the value" }));
    expect(await p.findByText("Found")).toBeInTheDocument();
    expect(asked(calls)).toHaveLength(2);
  });
});

it("keeps every lever value apart, also the one for everything", () => {
  const options = axisOptions(meta, {}).map(encodeAxis);
  expect(new Set(options).size).toBe(options.length);
  expect(options).toContain(encodeAxis({ lever: no_effect.request.lever, key: "*" }));
});
