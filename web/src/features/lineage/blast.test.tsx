import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { BlastMetric, BlastNode, BlastResponse } from "@/api/types";
import { byUnit, percent } from "@/lib/format";
import { type Call, fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { RulesPanel, Summary } from "./BlastPanel";
import {
  badgeOf,
  encodeRules,
  metricOf,
  parseRules,
  phantomCase,
  spreadOf,
  unknownRules,
} from "./blast";

const { blast: catalogue, blastSelected: selected } = fixtures;
const blast = selected.blast;
if (!blast) throw new Error("fixture without a selection");
const codes = catalogue.rules.map((r) => r.code);
const measure = catalogue.measure_label;
const holding = catalogue.rules.find((r) => r.rows.value > 0 && r.phantom?.value === 0);
const empty = catalogue.rules.find((r) => r.rows.value === 0);
const paying = catalogue.rules.find((r) => (r.phantom?.value ?? 0) > 0);
if (!holding || !empty || !paying || !measure) throw new Error("fixture lacks a kind of rule");

const money = (v: number) => byUnit(v, "money", { compact: true });
/** The page collapses the no-break space of money; the matcher does not do it for the expected text. */
const plain = (text: string) => text.replace(/\s/g, " ");
const nodeOf = (status: BlastNode["status"]) => {
  const node = blast.nodes.find((n) => n.status === status);
  if (!node) throw new Error(`fixture without a ${status} node`);
  return node;
};
const linkRules = (router: { state: { location: { search: string } } }) =>
  new URLSearchParams(router.state.location.search).get("rules");
const asked = (calls: Call[]) =>
  calls.filter((c) => c.url.pathname.endsWith("/lineage/blast-radius"));
const rule = (code: string) => screen.findByRole("checkbox", { name: new RegExp(`^${code}\\b`) });

describe("the link", () => {
  it("drops blanks and repeats and keeps the order it was written in", () => {
    expect(parseRules(undefined)).toEqual([]);
    expect(parseRules("")).toEqual([]);
    expect(parseRules("B, A,,B ,C")).toEqual(["B", "A", "C"]);
  });

  it("writes the catalogue order and nothing for an empty selection", () => {
    const [a, b, c] = codes;
    if (!a || !b || !c) throw new Error("fixture with fewer than three rules");
    expect(encodeRules(codes, [c, a])).toBe(`${a},${c}`);
    expect(encodeRules(codes, [])).toBeUndefined();
    expect(encodeRules(codes, ["unknown"])).toBeUndefined();
    expect(parseRules(encodeRules(codes, [b, a]))).toEqual(codes.filter((x) => x === a || x === b));
  });

  it("names the codes that the profile does not have", () => {
    expect(unknownRules(codes, [...codes.slice(0, 1), "ZZ9", "ZZ8"])).toEqual(["ZZ9", "ZZ8"]);
    expect(unknownRules(codes, codes)).toEqual([]);
  });
});

describe("badges", () => {
  const revenue = blast.metrics.find((m) => m.effect === "direct");
  const profit = blast.metrics.find((m) => m.effect === "partial");
  if (!revenue?.value || !profit?.value) throw new Error("fixture without direct and partial");
  const sized = (m: BlastMetric) => {
    const node = blast.nodes.find((n) => n.id === `metric.${m.id}`);
    if (!node) throw new Error("fixture without the node of a metric");
    return { node, metric: metricOf(blast.metrics, node) };
  };

  it("calls the amount of a metric phantom, with an arrow and its share, never a loss", () => {
    const { node, metric } = sized(revenue);
    const badge = badgeOf(node, metric, 1);
    expect(badge?.text).toBe(`▲ phantom ${money(revenue.value?.value ?? 0)}`);
    expect(revenue.share).not.toBeNull();
    expect(badge?.note).toBe(`${percent(revenue.share?.value ?? 0)} of the value`);
    expect(badge?.sign).toBe(revenue.value?.value);
    expect(badge?.text).not.toMatch(/loss|lost|revenue lost/i);
  });

  it("says that a partial effect is only a part of the metric", () => {
    const { node, metric } = sized(profit);
    expect(badgeOf(node, metric, 1)).toMatchObject({
      text: `▲ phantom ${money(profit.value?.value ?? 0)}`,
      note: "part of the change",
    });
  });

  it("counts rows that stop being quarantined as fewer quarantined", () => {
    const fewer = blast.nodes.find((n) => (n.rows?.value ?? 0) < 0);
    const more = blast.nodes.find((n) => (n.rows?.value ?? 0) > 0);
    if (!fewer?.rows || !more?.rows) throw new Error("fixture without both row nodes");
    expect(badgeOf(fewer, undefined, 1)).toEqual({
      text: expect.stringMatching(/^▼ [\d\s,.\u00a0\u202f]+ rows$/) as string,
      note: "fewer quarantined",
      sign: fewer.rows.value,
    });
    expect(badgeOf(more, undefined, 1)).toMatchObject({
      text: expect.stringMatching(/^▲ [\d\s,.\u00a0\u202f]+ rows$/) as string,
      note: null,
    });
  });

  it("gives a table an amount called phantom, and the gate the number of rules", () => {
    const table = blast.nodes.find((n) => n.value && !n.rows && !n.id.startsWith("metric."));
    if (!table?.value) throw new Error("fixture without a table with an amount");
    expect(badgeOf(table, undefined, 1)?.text).toBe(`▲ phantom ${money(table.value.value)}`);
    expect(badgeOf(nodeOf("origin"), undefined, 1)?.text).toBe("1 rule off");
    expect(badgeOf(nodeOf("origin"), undefined, 3)?.text).toBe("3 rules off");
  });

  it("marks a node of unknown size, and gives an unaffected one no line", () => {
    expect(badgeOf(nodeOf("reached"), undefined, 1)).toEqual({
      text: "size not known",
      note: null,
      sign: null,
    });
    expect(badgeOf(nodeOf("unaffected"), undefined, 1)).toBeNull();
  });

  it("lights the edges that carry rows", () => {
    const lit = spreadOf(blast.edges);
    expect(lit.size).toBe(blast.edges.filter((e) => e.affected).length);
    for (const e of blast.edges) expect(lit.has(`${e.source}>${e.target}`)).toBe(e.affected);
  });
});

describe("the case of the amount", () => {
  const { totals } = blast;
  const amount = totals.phantom;
  if (!amount) throw new Error("fixture without an amount");
  it("tells an amount, a sum of zero, rows without an amount and a profile without one apart", () => {
    expect(phantomCase(totals, "revenue")).toBe("amount");
    const nothing = { ...totals, phantom: { ...amount, value: 0 } };
    expect(phantomCase({ ...nothing, rows_counted: { ...amount, value: 0 } }, "revenue")).toBe(
      "zero",
    );
    // Rows that count but cannot be valued: the 0 is that of the others, so it is not "zero".
    const unvalued = { ...amount, value: 1 };
    expect(phantomCase({ ...nothing, rows_unvalued: unvalued }, "revenue")).toBe("none");
    expect(phantomCase({ ...totals, phantom: null }, "revenue")).toBe("none");
    expect(phantomCase(totals, null)).toBe("unmeasured");
  });
});

describe("Summary", () => {
  const show = (
    change: Partial<NonNullable<BlastResponse["blast"]>>,
    measureLabel: string | null = measure,
  ) => {
    const next = { ...blast, ...change };
    const response: BlastResponse = {
      ...selected,
      measure: measureLabel === null ? null : selected.measure,
      measure_label: measureLabel,
      blast: next,
    };
    const answer = phantomCase(next.totals, response.measure);
    render(<Summary response={response} phantom={answer} updating={false} />);
    return screen.getByTestId("blast-summary");
  };

  it("gives the amount as phantom, and warns that a better score is worse data", () => {
    const list = show({});
    expect(within(list).getByText(`Phantom amount on ${measure}`)).toBeInTheDocument();
    expect(screen.getByText(`Phantom values on ${measure}, not a loss.`)).toBeInTheDocument();
    expect(screen.queryByTestId("blast-why")).not.toBeInTheDocument();
    expect(screen.getByText(/The data are worse/)).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/lost revenue/i);
  });

  it("explains a phantom of zero by the records that do not count", () => {
    const amount = blast.totals.phantom;
    if (!amount) throw new Error("fixture without an amount");
    show({
      totals: {
        ...blast.totals,
        phantom: { ...amount, value: 0 },
        rows_counted: { ...amount, value: 0 },
      },
    });
    expect(screen.getByTestId("blast-why")).toHaveTextContent(
      `do not count in ${measure}, for example because their status excludes them`,
    );
  });

  it("says that the rows that count have no usable amount", () => {
    const list = show({ totals: { ...blast.totals, phantom: null } });
    expect(within(list).getByText("no usable amount")).toBeInTheDocument();
    expect(screen.getByTestId("blast-why")).toHaveTextContent("have no usable amount");
  });

  it("counts rows only in a profile that has no amount", () => {
    const list = show({ totals: { ...blast.totals, phantom: null } }, null);
    expect(within(list).queryByText(/Phantom amount/)).not.toBeInTheDocument();
    expect(screen.getByTestId("blast-why")).toHaveTextContent("only the rows are counted");
    expect(screen.getByText("Rows only.")).toBeInTheDocument();
  });
});

describe("RulesPanel", () => {
  const noop = () => undefined;
  const panel = (picked: string[] = []) =>
    render(
      <RulesPanel
        rules={catalogue.rules}
        measure={measure}
        picked={picked}
        unknown={[]}
        onToggle={noop}
        onClear={noop}
        onDropUnknown={noop}
      />,
    );

  it("says why a rule with a phantom of zero adds nothing, and that an empty one holds nothing", () => {
    panel();
    const row = screen.getByRole("checkbox", { name: new RegExp(`^${holding.code}\\b`) });
    expect(row).toHaveAccessibleDescription(
      new RegExp(`phantom 0: its records do not count in ${measure}`),
    );
    const none = screen.getByRole("checkbox", { name: new RegExp(`^${empty.code}\\b`) });
    expect(none).toHaveAccessibleDescription("No rows held back");
    const pays = screen.getByRole("checkbox", { name: new RegExp(`^${paying.code}\\b`) });
    expect(pays).toHaveAccessibleDescription(/phantom/);
    expect(pays).not.toHaveAccessibleDescription(/do not count/);
  });

  it("names the rows of a rule without a usable amount, and a profile without an amount", () => {
    const { rerender } = panel();
    const open = { ...holding, phantom: null };
    rerender(
      <RulesPanel
        rules={[open]}
        measure={measure}
        picked={[]}
        unknown={[]}
        onToggle={noop}
        onClear={noop}
        onDropUnknown={noop}
      />,
    );
    expect(screen.getByRole("checkbox")).toHaveAccessibleDescription(/no usable amount/);
    rerender(
      <RulesPanel
        rules={[open]}
        measure={null}
        picked={[]}
        unknown={[]}
        onToggle={noop}
        onClear={noop}
        onDropUnknown={noop}
      />,
    );
    expect(screen.getByRole("checkbox")).toHaveAccessibleDescription(/rows only/);
  });
});

describe("Data Lineage page with rules", () => {
  it("lists the rules, and each switch writes the link in catalogue order", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    const { router } = renderApp("/lineage");
    expect(await screen.findByRole("heading", { name: "Simulate DQ Rule Failure" })).toBeVisible();
    for (const code of codes) expect(await rule(code)).not.toBeChecked();
    expect(asked(calls).every((c) => !c.url.searchParams.has("rules"))).toBe(true);

    const [first, second] = [paying.code, holding.code];
    await user.click(await rule(second));
    await user.click(await rule(first));
    const expected = encodeRules(codes, [first, second]);
    await waitFor(() => {
      expect(linkRules(router)).toBe(expected);
    });
    await waitFor(() => {
      expect(asked(calls).some((c) => c.url.searchParams.getAll("rules").join() === expected)).toBe(
        true,
      );
    });
    expect(await rule(first)).toBeChecked();
    expect(await rule(second)).toBeChecked();

    await user.click(await rule(first));
    await waitFor(() => {
      expect(linkRules(router)).toBe(second);
    });
  });

  it("shows what would pass, the badges and the same numbers in the tables", async () => {
    const user = userEvent.setup();
    mockApi();
    renderApp(`/lineage?rules=${paying.code}`);
    const summary = await screen.findByTestId("blast-summary");
    expect(within(summary).getByText(`Phantom amount on ${measure}`)).toBeInTheDocument();
    expect(screen.getByTestId("blast-legend")).toBeVisible();

    const revenue = blast.metrics.find((m) => m.effect === "direct");
    const origin = nodeOf("origin");
    const badge = await screen.findByTestId(`lineage-badge-metric.${revenue?.id}`);
    expect(badge).toHaveTextContent(plain(`phantom ${money(revenue?.value?.value ?? 0)}`));
    expect(await screen.findByTestId(`lineage-badge-${origin.id}`)).toHaveTextContent("1 rule off");
    expect(await screen.findByTestId(`lineage-node-${origin.id}`)).toHaveAttribute(
      "data-state",
      "origin",
    );
    const reached = nodeOf("reached");
    expect(await screen.findByTestId(`lineage-node-${reached.id}`)).toHaveAttribute(
      "data-state",
      "reached",
    );
    expect(screen.getByTestId(`lineage-badge-${reached.id}`)).toHaveTextContent("size not known");

    const section = screen
      .getByRole("heading", { name: "Numbers behind the graph" })
      .closest("section") as HTMLElement;
    for (const toggle of within(section).getAllByRole("button", { name: /Show as table/ })) {
      await user.click(toggle);
    }
    const metrics = within(section).getByRole("table", {
      name: "Effect of the selected rules on the metrics",
    });
    const row = within(metrics).getByRole("row", { name: new RegExp(`^${revenue?.label}`) });
    expect(row).toHaveTextContent(plain(byUnit(revenue?.value?.value ?? 0, "money")));
    expect(row).toHaveTextContent(percent(revenue?.share?.value ?? 0));
    const nodes = within(section).getByRole("table", {
      name: "Nodes reached by the selected rules",
    });
    expect(within(nodes).getAllByRole("row")).toHaveLength(
      blast.nodes.filter((n) => n.status !== "unaffected").length + 1,
    );
  });

  it("pauses Impact Mode while rules are on and says so", async () => {
    mockApi();
    renderApp(`/lineage?rules=${paying.code}&impact=1`);
    const toggle = await screen.findByRole("switch", { name: /Impact Mode/ });
    await waitFor(() => {
      expect(toggle).toBeDisabled();
    });
    expect(screen.getByText("paused: rules are on")).toBeInTheDocument();
  });

  it("clears the selection and the link", async () => {
    const user = userEvent.setup();
    mockApi();
    const { router } = renderApp(`/lineage?rules=${paying.code}`);
    await screen.findByTestId("blast-summary");
    await user.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => {
      expect(linkRules(router)).toBeNull();
    });
    expect(screen.queryByTestId("blast-summary")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Clear" })).toBeDisabled();
  });

  it("ignores a code the profile does not have, says so, and can keep the known ones", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    const { router } = renderApp(`/lineage?rules=ZZ9,${paying.code}`);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("ZZ9");
    expect(alert).toHaveTextContent(`Known rules: ${codes.join(", ")}`);
    expect(await rule(paying.code)).toBeChecked();
    await screen.findByTestId("blast-summary");
    expect(asked(calls).flatMap((c) => c.url.searchParams.getAll("rules"))).not.toContain("ZZ9");

    await user.click(within(alert).getByRole("button", { name: "Keep the known rules" }));
    await waitFor(() => {
      expect(linkRules(router)).toBe(paying.code);
    });
    expect(screen.queryByText("ZZ9", { exact: false })).not.toBeInTheDocument();
  });

  it("drops a link made only of unknown codes without asking for a selection", async () => {
    const user = userEvent.setup();
    const calls = mockApi();
    const { router } = renderApp("/lineage?rules=ZZ9");
    const alert = await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "Keep the known rules" })).not.toBeInTheDocument();
    expect(asked(calls).every((c) => !c.url.searchParams.has("rules"))).toBe(true);
    await user.click(within(alert).getByRole("button", { name: "Clear the selection" }));
    await waitFor(() => {
      expect(linkRules(router)).toBeNull();
    });
  });

  it("offers a retry when the answer for the selection fails", async () => {
    const user = userEvent.setup();
    let fail = true;
    mockApi({
      "/lineage/blast-radius": ({ url }) => {
        if (!url.searchParams.has("rules")) return catalogue;
        if (!fail) return selected;
        return new Response(
          JSON.stringify({
            code: "unknown_rule",
            message: "The selection could not be read.",
            trace_id: "t-9",
            details: {},
          }),
          { status: 422 },
        );
      },
    });
    renderApp(`/lineage?rules=${paying.code}`);
    expect(await screen.findByText("The selection could not be read.")).toBeInTheDocument();
    expect(screen.queryByTestId("blast-summary")).not.toBeInTheDocument();
    expect(await rule(paying.code)).toBeChecked();
    fail = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("blast-summary")).toBeInTheDocument();
    expect(screen.queryByText("The selection could not be read.")).not.toBeInTheDocument();
  });

  it("keeps the graph usable when the catalogue fails", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    mockApi({
      "/lineage/blast-radius": () =>
        new Response(
          JSON.stringify({
            code: "internal_error",
            message: "The rules could not be read.",
            trace_id: "t-8",
            details: {},
          }),
          { status: 500 },
        ),
    });
    const { router } = renderApp("/lineage");
    expect(await screen.findByText("The rules could not be read.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    const first = fixtures.lineage.nodes[0];
    if (!first) throw new Error("fixture without nodes");
    await user.click(await screen.findByTestId(`lineage-node-${first.id}`));
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("node")).toBe(first.id);
    });
    expect(screen.getByRole("group", { name: /Lineage graph/ })).toBeInTheDocument();
  });

  it("works from the keyboard: Tab to a rule, Space switches it, the rest of the page is untouched", async () => {
    const user = userEvent.setup();
    const { router } = (mockApi(), renderApp("/lineage"));
    const target = await rule(paying.code);
    target.focus();
    expect(target).toHaveFocus();
    await user.keyboard(" ");
    await waitFor(() => {
      expect(linkRules(router)).toBe(paying.code);
    });
    expect(target).toBeChecked();
    expect(target).toHaveFocus();
    await user.keyboard(" ");
    await waitFor(() => {
      expect(linkRules(router)).toBeNull();
    });
  });
});
