/** Tornado bars whose size rests on a reaction that the data do not show. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { WhatIfResponse } from "@/api/types";
import { downloadReport, type Report } from "@/lib/excel";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { MARK, tornadoBars, tornadoOption } from "./charts";

vi.mock("@/lib/excel", { spy: true });

const { simulate } = fixtures;
const marked = simulate.tornado.filter((r) => r.unmeasured);
const [row] = marked;
if (!row?.notice) throw new Error("fixture without an unmeasured bar");
const notice = row.notice;
const bars = tornadoBars(simulate, "revenue", (_lever, key) => key);
const index = bars.findIndex((b) => b.row === row);

/** An answer stored before the field existed: the defaults, which claim nothing. */
const before = (): WhatIfResponse => ({
  ...simulate,
  tornado: simulate.tornado.map((r) => ({ ...r, unmeasured: false, notice: null })),
});
const table = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await screen.findByRole("button", { name: /^Show as table.*Effect of each/ }));
  return screen.getByRole("region", { name: /^Effect of each lever/ });
};

interface Item {
  itemStyle?: { color: string; borderColor: string };
}

describe("the chart", () => {
  const option = tornadoOption(bars, 0.1, "x", bars.length);
  const [low, high, hatch] = option.series as { data: unknown[]; name: string }[];

  it("mutes and hatches both sides of the marked bars and no other", () => {
    for (const side of [low, high]) {
      const styled = (side?.data as Item[]).map((d) => d.itemStyle !== undefined);
      expect(styled).toEqual(bars.map((b) => b.row.unmeasured));
    }
    expect(hatch?.data).toEqual([
      [bars[index]?.low.value, index],
      [bars[index]?.high.value, index],
    ]);
  });

  it("marks the name as well, and leaves the hatching out of the legend", () => {
    const names = (option.yAxis as { data: string[] }).data;
    expect(names.filter((n) => n.endsWith(MARK))).toEqual([`${bars[index]?.name} ${MARK}`]);
    expect((option.legend as { data: string[] }).data).toEqual([low?.name, high?.name]);
  });

  it("gives the reason of the API in the tooltip, for this bar only", () => {
    const { formatter } = option.tooltip as {
      formatter: (p: { dataIndex: number }[]) => string;
    };
    const tooltip = (dataIndex: number) => {
      const host = document.createElement("div");
      host.innerHTML = formatter([{ dataIndex }]);
      return host;
    };
    expect(tooltip(index)).toHaveTextContent(notice);
    expect(tooltip(index).querySelectorAll("dd")).toHaveLength(3);
    const other = bars.findIndex((b) => !b.row.unmeasured);
    expect(tooltip(other)).not.toHaveTextContent(/data do not show/);
  });

  it("marks nothing by itself when the field is not set", () => {
    const old = tornadoOption(
      tornadoBars(before(), "revenue", (_l, k) => k),
      0.1,
      "x",
      1,
    );
    const [first, , none] = old.series as { data: Item[] }[];
    expect(first?.data.some((d) => d.itemStyle)).toBe(false);
    expect(none?.data).toEqual([]);
    expect(JSON.stringify((old.yAxis as { data: string[] }).data)).not.toContain(MARK);
  });
});

describe("the table under it", () => {
  it("carries the mark and the reason in words, also into the report", async () => {
    const download = vi.mocked(downloadReport).mockResolvedValue();
    const user = userEvent.setup();
    mockApi();
    renderApp("/what-if");
    const region = await table(user);
    expect(within(region).getAllByText("Reaction not measured")).toHaveLength(marked.length);
    const line = within(region).getByText(notice).closest("tr");
    expect(line).toHaveTextContent(row.lever_label);
    expect(screen.getByRole("img", { name: /marked †: reaction not measured/ })).toBeVisible();

    const root = region.parentElement as HTMLElement;
    await user.click(within(root).getByRole("button", { name: "Export Excel" }));
    const report = download.mock.lastCall?.[0] as Report;
    const column = report.columns.findIndex((c) => c.header === "Caution");
    const cells = report.rows.map((r) => r[column]);
    expect(cells.filter(Boolean)).toEqual([`Reaction not measured. ${notice}`]);
  });

  it("neither marks a bar nor calls one measured when the answer has no field", async () => {
    const user = userEvent.setup();
    mockApi({ "/whatif/simulate": before });
    renderApp("/what-if");
    const region = await table(user);
    expect(within(region).queryByRole("columnheader", { name: "Caution" })).toBeNull();
    expect(within(region).queryByText(/measured/i)).toBeNull();
  });
});
