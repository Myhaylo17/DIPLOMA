import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { QualitySummary } from "@/api/types";
import { EMPTY, money, number, percent } from "@/lib/format";
import { type Call, fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import { PAGE_SIZE } from "./QuarantineInspector";
import { sankeyOption } from "./sankey";

const { quality, quarantine } = fixtures;
const pages = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/quarantine"));
const last = (calls: Call[]) => pages(calls).at(-1)?.url.searchParams;
const rulesTable = () => screen.findByRole("region", { name: "Data quality rules" });

describe("data quality page", () => {
  it("proves that no row was lost", async () => {
    mockApi();
    renderApp("/quality");
    const balance = await screen.findByRole("region", { name: "Row balance" });
    expect(within(balance).getByText("no row was lost")).toBeInTheDocument();
  });

  it("does not claim a balance that is not there", async () => {
    const broken: QualitySummary = {
      ...quality,
      selected: { ...quality.selected, rows_ok: { ...quality.selected.rows_ok, value: 1 } },
    };
    mockApi({ "/quality/summary": () => broken });
    renderApp("/quality");
    expect(await screen.findByText("the counts do not add up")).toBeInTheDocument();
  });

  it("filters the inspector by a rule and keeps the rule in the link", async () => {
    const calls = mockApi();
    Element.prototype.scrollIntoView = vi.fn();
    const user = userEvent.setup();
    const { router } = renderApp("/quality");
    const rule = quality.rules.find((r) => r.severity === "error" && r.rows.value > 0);
    await user.click(
      within(await rulesTable()).getByRole("button", { name: `Inspect ${rule?.code ?? ""}` }),
    );
    await waitFor(() => {
      expect(last(calls)?.get("rule_code")).toBe(rule?.code);
    });
    expect(router.state.location.search).toContain(`rule_code=${rule?.code ?? ""}`);
  });

  it.each(["hover", "keyboard focus"])("explains a rule in plain words on %s", async (way) => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/quality");
    const rule = fixtures.quality.rules.find((r) => r.severity === "warning");
    if (!rule) throw new Error("fixture without a warning rule");
    const trigger = await screen.findByRole("button", {
      name: new RegExp(`^${rule.code} ${rule.name}`),
    });
    if (way === "hover") await user.hover(trigger);
    else
      act(() => {
        trigger.focus();
      });
    const tooltip = await screen.findByRole("tooltip");
    for (const text of [rule.title, rule.checks, rule.risk, rule.action]) {
      expect(tooltip).toHaveTextContent(text);
    }
  });

  it("offers inspection only for rules that quarantine", async () => {
    mockApi();
    renderApp("/quality");
    const table = await rulesTable();
    const errors = quality.rules.filter((r) => r.severity === "error" && r.rows.value > 0);
    expect(within(table).getAllByRole("button", { name: /^Inspect / })).toHaveLength(errors.length);
  });

  it("pages through the quarantine and starts over for another rule", async () => {
    const calls = mockApi({
      "/quality/quarantine": ({ url }) => ({
        ...quarantine,
        total: PAGE_SIZE * 3,
        offset: Number(url.searchParams.get("offset")),
      }),
    });
    const user = userEvent.setup();
    renderApp("/quality");
    await user.click(await screen.findByRole("button", { name: "Next page" }));
    await waitFor(() => {
      expect(last(calls)?.get("offset")).toBe(String(PAGE_SIZE));
    });
    const rule = quality.rules.find((r) => r.severity === "error");
    await choose(user, "Rule", new RegExp(`^${rule?.code ?? ""}`));
    await waitFor(() => {
      expect(last(calls)?.get("rule_code")).toBe(rule?.code);
    });
    expect(last(calls)?.get("offset")).toBe("0");
  });

  it("shows the raw record of the picked row", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/quality");
    const item = quarantine.items[1];
    if (!item) throw new Error("fixture with one row");
    await user.click(
      await screen.findByRole("button", { name: `Show JSON of record ${item.booking_id}` }),
    );
    const raw = screen.getByRole("region", { name: "Raw record" });
    expect(within(raw).getByText(new RegExp(`"extract_seq": ${item.extract_seq}`))).toBeVisible();
  });
});

const TITLE = "Value carried by rejected rows";
const { materiality } = quality;
if (!materiality) throw new Error("fixture without materiality");
const valueTable = () =>
  screen.findByRole("region", { name: "Value carried by rejected rows, by rule" });
const panel = async () => {
  await valueTable();
  const section = screen.getByRole("heading", { name: TITLE }).closest("section");
  if (!section) throw new Error("panel without a section");
  return within(section);
};
const rowCodes = (table: HTMLElement) =>
  within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) => /R\d+/.exec(row.textContent)?.[0]);

describe("value carried by rejected rows", () => {
  it("shows the total with the rows behind it and the rows left out of the sum", async () => {
    mockApi();
    renderApp("/quality");
    const view = await panel();
    const { total } = materiality;
    expect(
      view.getByRole("button", {
        name: new RegExp(
          `^Value in rejected rows: ${money(total.value?.value ?? 0, { compact: true }).replace(/[.+]/g, "\\$&")}`,
        ),
      }),
    ).toBeVisible();
    for (const [label, num] of [
      ["Rows behind it", total.rows_valued],
      ["Other currency", total.rows_other_currency],
      ["No usable amount", total.rows_no_amount],
    ] as const) {
      expect(
        view.getByRole("button", { name: new RegExp(`^${label}: ${number(num.value)}\\.`) }),
      ).toBeVisible();
    }
    expect(view.getByText(materiality.note)).toBeVisible();
  });

  it("lists the rules by value, largest first, and the rules without a value last", async () => {
    mockApi();
    renderApp("/quality");
    const table = await valueTable();
    const value = (code: string) =>
      materiality.rules.find((r) => r.rule_code === code)?.value?.value ?? null;
    const expected = materiality.rules
      .map((r) => r.rule_code)
      .sort((a, b) => (value(b) ?? -1) - (value(a) ?? -1));
    expect(rowCodes(table)).toEqual(expected);
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(expect.arrayContaining(["Rule", "Value", "Share of the value", "Rows valued"]));
  });

  it("gives each rule its value, its share of the total and its rows", async () => {
    mockApi();
    renderApp("/quality");
    const table = await valueTable();
    const rule = materiality.rules.find((r) => r.value);
    const total = materiality.total.value?.value;
    if (!rule?.value || !total) throw new Error("fixture without a valued rule");
    const row = within(table).getByRole("row", { name: new RegExp(rule.rule_code) });
    expect(
      within(row).getByRole("button", { name: new RegExp(`^${rule.rule_code} value: `) })
        .textContent,
    ).toBe(money(rule.value.value));
    expect(row).toHaveTextContent(percent(rule.value.value / total));
    expect(
      within(row).getByRole("button", { name: new RegExp(`^${rule.rule_code} rows valued: `) }),
    ).toHaveTextContent(number(rule.rows_valued.value));
  });

  it("shows a rule without a value as a dash with the reason, not as zero", async () => {
    mockApi();
    renderApp("/quality");
    const table = await valueTable();
    const rule = materiality.rules.find((r) => r.value === null);
    if (!rule) throw new Error("fixture without a rule that has no value");
    const row = within(table).getByRole("row", { name: new RegExp(rule.rule_code) });
    expect(row).toHaveTextContent(EMPTY);
    expect(row).toHaveTextContent("other currency only");
    expect(row).not.toHaveTextContent(money(0));
    expect(within(row).queryByRole("button", { name: /value: / })).toBeNull();
  });

  it("names the reason a rule has no value", async () => {
    const [first] = materiality.rules;
    const rest = materiality.rules.slice(2);
    if (!first) throw new Error("fixture without rules");
    const none = (code: string, other: number, missing: number) => ({
      ...first,
      rule_code: code,
      value: null,
      rows_valued: { ...first.rows_valued, value: 0 },
      rows_other_currency: { ...first.rows_other_currency, value: other },
      rows_no_amount: { ...first.rows_no_amount, value: missing },
    });
    mockApi({
      "/quality/summary": () => ({
        ...quality,
        materiality: { ...materiality, rules: [none("R01", 0, 3), none("R02", 2, 3), ...rest] },
      }),
    });
    renderApp("/quality");
    const table = await valueTable();
    expect(within(table).getByRole("row", { name: /R01/ })).toHaveTextContent("no usable amount");
    expect(within(table).getByRole("row", { name: /R02/ })).toHaveTextContent(
      "no row could be valued",
    );
  });

  it("is hidden when the profile has no value to read", async () => {
    mockApi({ "/quality/summary": () => ({ ...quality, materiality: null }) });
    renderApp("/quality");
    await rulesTable();
    expect(screen.queryByRole("heading", { name: TITLE })).toBeNull();
  });

  it("says so when nothing was rejected", async () => {
    const zero = (num: { value: number; explain_key: string }) => ({ ...num, value: 0 });
    const { total } = materiality;
    mockApi({
      "/quality/summary": () => ({
        ...quality,
        materiality: {
          ...materiality,
          rules: [],
          total: {
            value: null,
            rows_valued: zero(total.rows_valued),
            rows_other_currency: zero(total.rows_other_currency),
            rows_no_amount: zero(total.rows_no_amount),
          },
        },
      }),
    });
    renderApp("/quality");
    await rulesTable();
    const view = within(
      screen.getByRole("heading", { name: TITLE }).closest("section") as HTMLElement,
    );
    expect(view.getByText("Nothing was rejected in this selection.")).toBeVisible();
    expect(view.queryByRole("table")).toBeNull();
  });

  it("inspects a rule from its row and keeps the rule in the link", async () => {
    const calls = mockApi();
    Element.prototype.scrollIntoView = vi.fn();
    const user = userEvent.setup();
    const { router } = renderApp("/quality");
    const code = materiality.rules[0]?.rule_code ?? "";
    const view = await panel();
    await user.click(view.getByRole("button", { name: `Inspect ${code}` }));
    await waitFor(() => {
      expect(last(calls)?.get("rule_code")).toBe(code);
    });
    expect(router.state.location.search).toContain(`rule_code=${code}`);
  });

  it("explains the total and a rule with the keys of the API", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    renderApp("/quality");
    const view = await panel();
    await user.click(view.getByRole("button", { name: /^Value in rejected rows: / }));
    await screen.findByRole("dialog", { name: fixtures.explain.title });
    const asked = (key: string) =>
      calls.some((c) => c.url.pathname === `/api/v1/lineage/explain/${encodeURIComponent(key)}`);
    expect(asked(materiality.total.value?.explain_key ?? "")).toBe(true);

    await user.keyboard("{Escape}");
    const rule = materiality.rules.find((r) => r.value);
    await user.click(
      view.getByRole("button", { name: new RegExp(`^${rule?.rule_code ?? ""} value: `) }),
    );
    await waitFor(() => {
      expect(asked(rule?.value?.explain_key ?? "")).toBe(true);
    });
  });

  it("offers the table as an Excel report", async () => {
    mockApi();
    renderApp("/quality");
    const view = await panel();
    expect(view.getByRole("button", { name: /Export Excel/ })).toBeEnabled();
  });

  it("follows the batch of the link", async () => {
    const calls = mockApi();
    renderApp("/quality?batch_id=b-7");
    await valueTable();
    expect(
      calls
        .filter((c) => c.url.pathname.endsWith("/quality/summary"))
        .at(-1)
        ?.url.searchParams.get("batch_id"),
    ).toBe("b-7");
  });

  it("never calls the value lost revenue outside the API's own note", async () => {
    mockApi();
    renderApp("/quality");
    const view = await panel();
    const section = screen.getByRole("heading", { name: TITLE }).closest("section");
    const text = (section?.textContent ?? "").replace(materiality.note, "");
    expect(text).not.toMatch(/\b(lost|loss|losses|missed)\b/i);
    expect(view.getByText(materiality.note)).toBeVisible();
  });
});

describe("Sankey", () => {
  it("labels nodes with their rows and drops empty paths", () => {
    const option = JSON.stringify(sankeyOption(quality));
    expect(option).toContain(number(quality.selected.rows_in.value));
    const [link] = quality.sankey.links.filter((l) => l.rule_code !== null);
    if (!link) throw new Error("fixture without quarantine");
    const empty: QualitySummary = {
      ...quality,
      sankey: {
        ...quality.sankey,
        links: quality.sankey.links.map((l) =>
          l === link ? { ...l, rows: { ...l.rows, value: 0 } } : l,
        ),
      },
    };
    expect(JSON.stringify(sankeyOption(empty))).not.toContain(`"${link.target}"`);
  });
});
