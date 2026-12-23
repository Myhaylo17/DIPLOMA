import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { QualitySummary } from "@/api/types";
import { number } from "@/lib/format";
import { type Call, fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import { PAGE_SIZE } from "./QuarantineInspector";
import { sankeyOption } from "./sankey";

const { quality, quarantine } = fixtures;
const pages = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/quarantine"));
const last = (calls: Call[]) => pages(calls).at(-1)?.url.searchParams;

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
    await user.click(await screen.findByRole("button", { name: `Inspect ${rule?.code ?? ""}` }));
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
    await screen.findByRole("region", { name: "Data quality rules" });
    const errors = quality.rules.filter((r) => r.severity === "error" && r.rows.value > 0);
    expect(screen.getAllByRole("button", { name: /^Inspect / })).toHaveLength(errors.length);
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
