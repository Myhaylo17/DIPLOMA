/** The executive report must say what the API said, and nothing when the answers disagree. */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ExcelJS from "exceljs";
import type { MetaSchema, Scenario } from "@/api/types";
import { buildWorkbookOf, downloadSheets, type Sheet } from "@/lib/excel";
import { setCurrency } from "@/lib/format";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { checkVersions } from "./answers";
import { SHEET, splitScenarios } from "./sheets";

vi.mock("@/lib/excel", { spy: true });

const { meta, overview, decomposition, health, simulate } = fixtures;
const download = vi.mocked(downloadSheets);
const NAME = "Download Executive Report";
const button = () => screen.findByRole("button", { name: NAME });

beforeEach(() => {
  download.mockReset();
  download.mockResolvedValue();
});

const sheets = (): Sheet[] => download.mock.lastCall?.[1] ?? [];
const sheet = (name: string): Sheet => {
  const found = sheets().find((s) => s.sheetName === name);
  if (!found) throw new Error(`no sheet ${name}`);
  return found;
};
const textOf = (s: Sheet) => JSON.stringify([s.facts, s.rows, s.more]);

/** Written to a file and read back: what Excel gets. */
async function read(): Promise<ExcelJS.Workbook> {
  const buffer = await (await buildWorkbookOf("Executive Report", sheets())).xlsx.writeBuffer();
  const book = new ExcelJS.Workbook();
  await book.xlsx.load(buffer);
  return book;
}

function saved(id: string, more: Partial<Scenario> = {}): Scenario {
  const [lever] = meta.whatif?.levers ?? [];
  return {
    id,
    name: `Plan ${id}`,
    profile: meta.profile.id,
    created_at: "2026-03-01T10:00:00+00:00",
    data_version: simulate.data_version,
    stale: false,
    levers: { [lever?.id ?? ""]: { "*": 0.05 } },
    use_elasticity: true,
    filters: {},
    result: simulate,
    ...more,
  };
}
const withScenarios = (scenarios: Scenario[]) =>
  mockApi({ "/whatif/scenarios": () => ({ scenarios }) });

describe("executive report", () => {
  it("is offered on the overview and on the scenario comparison", async () => {
    mockApi();
    const first = renderApp("/");
    expect(await button()).toBeEnabled();
    first.unmount();
    renderApp("/scenarios");
    expect(await button()).toBeEnabled();
  });

  it("names its sheets and the file like any other export", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalledOnce();
    });
    expect(sheets().map((s) => s.sheetName)).toEqual([
      SHEET.summary,
      SHEET.kpis,
      SHEET.drivers,
      SHEET.decomposition,
      SHEET.scenarios,
    ]);
    expect(download.mock.lastCall?.[2]).toMatch(
      /^overview_executive-report_\d{4}-\d\d-\d\d\.xlsx$/,
    );
  });

  it("states where the numbers come from in the summary", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    const { facts, rows } = sheet(SHEET.summary);
    const fact = Object.fromEntries(facts);
    expect(fact["Data"]).toBe(meta.profile.data_label);
    expect(fact["Data version"]).toBe(overview.data_version);
    expect(fact["Run"]).toBe(health.data["run_id"]);
    expect(fact["Profile"]).toBe(meta.profile.label);
    expect(fact["Period"]).toMatch(/^P0 .+ → P1 /);
    expect(fact["Filters"]).toBe("None (all segments)");
    expect(fact["Exported"]).toMatch(/\d{4}/);
    const headline = rows.find((r) => r[0] === "Headline")?.[1];
    expect(headline).toMatch(
      new RegExp(`^${overview.metric_label} rose by .+ \\(.+\\) in .+ against .+\\.$`),
    );
    expect(rows.filter((r) => r[0] === "Caveat").map((r) => r[1])).toEqual(
      expect.arrayContaining(overview.notices.map((n) => n.message)),
    );
  });

  it("writes the numbers of the API unrounded, in the format of their unit", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    const book = await read();
    const kpis = book.getWorksheet(SHEET.kpis);
    const header = (kpis?.views[0] as { ySplit: number }).ySplit;
    overview.kpis.forEach((k, i) => {
      const row = kpis?.getRow(header + 1 + i);
      expect(row?.getCell(1).value).toBe(k.label);
      expect(row?.getCell(3).value).toBe(k.base?.value);
      expect(row?.getCell(4).value).toBe(k.comparison?.value);
      expect(row?.getCell(5).value).toBe(k.change?.value);
      expect(row?.getCell(3).numFmt).toBe(k.unit === "share" ? "0.0%" : '#,##0.00 "₴"');
      // A-037: no percentage of a share, none against a base of 0 or below.
      const base = k.base?.value ?? 0;
      const pct = k.change_pct?.value ?? null;
      const shown = k.unit === "share" ? null : base <= 0 ? "n/m" : pct;
      expect(row?.getCell(6).value).toBe(shown);
    });
    expect(overview.kpis.some((k) => k.unit === "share")).toBe(true);
    expect(overview.kpis.some((k) => k.unit !== "share" && (k.base?.value ?? 0) < 0)).toBe(true);

    const steps = book.getWorksheet(SHEET.decomposition);
    const start = (steps?.views[0] as { ySplit: number }).ySplit;
    decomposition.steps.forEach((s, i) => {
      expect(steps?.getRow(start + 1 + i).getCell(3).value).toBe(s.value.value);
    });
    const after = start + 1 + decomposition.steps.length;
    expect(steps?.getRow(after).getCell(1).value).toBe("Residual");
    expect(steps?.getRow(after).getCell(3).value).toBe(decomposition.residual.value);
    expect(steps?.getRow(after + 1).getCell(3).numFmt).toBe("0.0E+00");
    expect(steps?.getRow(after + 2).getCell(3).value).toBe(decomposition.change.value);

    expect(textOf(sheet(SHEET.drivers))).toContain("not a proof of cause");
    for (const driver of decomposition.drivers) {
      for (const group of driver.groups) {
        const rows = sheet(SHEET.drivers).rows.filter(
          (r) => r[0] === driver.label && r[2] === group.label,
        );
        expect(rows.length).toBeGreaterThan(0);
        const sum = rows.reduce((t, r) => t + Number(r[4]), 0);
        expect(sum).toBeCloseTo(driver.effect.value, 2);
        expect(rows.every((r) => r[1] === driver.effect.value)).toBe(true);
      }
    }
  });

  it("lists the segments under the steps, one column per factor", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    const [table] = sheet(SHEET.decomposition).more ?? [];
    expect(table?.rows).toHaveLength(decomposition.segments.length);
    const first = decomposition.segments[0];
    expect(table?.rows[0]).toEqual(
      expect.arrayContaining([first?.base.value, first?.comparison.value, first?.change.value]),
    );
    const factors = decomposition.steps.filter((s) => s.kind === "factor");
    expect(table?.columns.map((c) => c.header)).toEqual(
      expect.arrayContaining(factors.map((f) => f.label)),
    );
  });

  it("takes its scope from the link, also on the scenario comparison", async () => {
    const calls = withScenarios([]);
    const user = userEvent.setup();
    renderApp(
      "/scenarios?metric_id=profit&base_from=2025-10-01&base_to=2025-11-01&period_from=2025-11-01&period_to=2025-12-01",
    );
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    for (const path of ["/overview", "/decomposition"]) {
      const call = calls.find((c) => c.url.pathname.endsWith(path));
      expect(Object.fromEntries(call?.url.searchParams ?? [])).toMatchObject({
        metric_id: "profit",
        base_from: "2025-10-01",
        period_to: "2025-12-01",
      });
    }
    expect(download.mock.lastCall?.[2]).toMatch(/^scenario-comparison_executive-report_/);
  });

  it("uses what the page has already loaded", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    renderApp("/");
    await screen.findByRole("region", { name: "Summary" });
    const before = (path: string) => calls.filter((c) => c.url.pathname.endsWith(path)).length;
    await waitFor(() => {
      expect(before("/decomposition")).toBe(1);
    });
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    expect(before("/overview")).toBe(1);
    expect(before("/decomposition")).toBe(1);
  });

  it("shows progress on the button and does not start a second build", async () => {
    mockApi();
    let finish: () => void = () => undefined;
    download.mockImplementation(() => new Promise<void>((resolve) => (finish = resolve)));
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    const busy = await screen.findByRole("button", { name: "Building report…" });
    expect(busy).toHaveAttribute("aria-busy", "true");
    expect(busy).toBeDisabled();
    finish();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: NAME })).toBeEnabled();
    });
    expect(download).toHaveBeenCalledOnce();
  });
});

describe("answers of different versions", () => {
  it("builds nothing, names the versions and builds after a retry", async () => {
    let other = true;
    const stale = { ...decomposition, data_version: "0000000000000000" };
    mockApi({ "/decomposition": () => (other ? stale : decomposition) });
    const user = userEvent.setup();
    renderApp("/scenarios");
    await user.click(await button());
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("different data versions");
    expect(alert).toHaveTextContent(`Overview ${overview.data_version}`);
    expect(alert).toHaveTextContent("Decomposition 0000000000000000");
    expect(download).not.toHaveBeenCalled();
    other = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(download).toHaveBeenCalledOnce();
    });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("refuses an answer without a version", () => {
    const answers = {
      overview,
      decomposition,
      health: { ...health, data_version: null },
      scenarios: null,
    };
    expect(() => checkVersions(answers)).toThrow(/Health none/);
  });
});

describe("scenarios in the report", () => {
  it("brings figures of current scenarios and only the names of the others", async () => {
    const [lever] = meta.whatif?.levers ?? [];
    withScenarios([
      saved("now"),
      saved("old", { stale: true, data_version: "before" }),
      saved("odd", { data_version: "elsewhere" }),
      saved("empty", { result: null }),
      saved("flat", { use_elasticity: false }),
    ]);
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    const scenarios = sheet(SHEET.scenarios);
    const names = scenarios.rows.map((r) => r[0]);
    expect(names).toContain("Plan now");
    expect(names).toContain("Plan flat");
    expect(names).not.toContain("Plan old");
    expect(names).not.toContain("Plan odd");
    const now = scenarios.rows.find(
      (r) => r[0] === "Plan now" && r[1] === meta.metrics.find((m) => m.id === "revenue")?.label,
    );
    expect(now?.slice(5, 10)).toEqual([
      simulate.revenue.baseline.value,
      simulate.revenue.median.value,
      simulate.revenue.intervals.find((i) => i.coverage === 0.9)?.low.value,
      simulate.revenue.intervals.find((i) => i.coverage === 0.9)?.high.value,
      simulate.revenue.probability_positive.value,
    ]);
    expect(now?.[10]).toBe("Yes");
    expect(now?.[2]).toContain(lever?.label ?? "");
    expect(now?.[4]).toBe("On");
    expect(scenarios.rows.find((r) => r[0] === "Plan flat")?.[4]).toBe("Off");

    const [without] = scenarios.more ?? [];
    expect(without?.rows.map((r) => [r[0], r[1]])).toEqual([
      ["Plan old", "Saved on older data"],
      ["Plan odd", "Its data version cannot be matched to this report"],
      ["Plan empty", "No stored result"],
    ]);
    const figures = JSON.stringify(without?.rows);
    expect(figures).not.toContain(String(simulate.revenue.median.value));
    const summary = sheet(SHEET.summary).rows.find((r) => r[0] === "Scenarios");
    expect(summary?.[1]).toBe(
      `2 with figures; 3 without figures, named on the sheet ${SHEET.scenarios}.`,
    );
    const caveats = sheet(SHEET.summary)
      .rows.filter((r) => r[0] === "Caveat")
      .map((r) => (typeof r[1] === "string" ? r[1] : ""));
    expect(caveats.some((c) => c.startsWith("Elasticity is off") && c.includes("Plan flat"))).toBe(
      true,
    );
    expect(caveats.some((c) => c.startsWith("Plan now: "))).toBe(true);
  });

  it("carries the warning about unmeasured reactions, and one about elasticity", async () => {
    const [row] = simulate.elasticity;
    const result = { ...simulate, unmeasured: { groups: [row?.group ?? ""], leading: true } };
    const off = { code: "elasticity_off", message: "Elasticity is off here.", context: {} };
    withScenarios([
      saved("now", { result }),
      saved("flat", { use_elasticity: false, result: { ...simulate, notices: [off] } }),
    ]);
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    const caveats = sheet(SHEET.summary)
      .rows.filter((r) => r[0] === "Caveat")
      .map((r) => (typeof r[1] === "string" ? r[1] : ""));
    expect(
      caveats.filter((c) => /^Plan now: At least half of the price effect/.test(c)),
    ).toHaveLength(1);
    expect(caveats.filter((c) => c.includes("Elasticity is off"))).toEqual([
      "Plan flat: Elasticity is off here.",
    ]);
  });

  it("builds nothing when the currency on screen changed on the way", async () => {
    withScenarios([]);
    download.mockImplementation((_title, _sheets, _name, check) => {
      setCurrency("€");
      check?.();
      return Promise.resolve();
    });
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    expect(await screen.findByRole("alert")).toHaveTextContent("The profile changed");
  });

  it("says that nothing is saved", async () => {
    withScenarios([]);
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    expect(sheet(SHEET.scenarios).rows).toEqual([["No scenarios are saved for this profile."]]);
    expect(sheet(SHEET.summary).rows).toContainEqual(["Scenarios", "None saved for this profile."]);
  });

  it("splits by the report's version, not by the screen's", () => {
    const split = splitScenarios([saved("a"), saved("b", { data_version: "x" })], "x");
    expect(split.current.map((s) => s.id)).toEqual(["b"]);
    expect(split.other.map((o) => o.scenario.id)).toEqual(["a"]);
  });
});

describe("a profile without What-If", () => {
  it("leaves the sheet out, says so and does not ask for scenarios", async () => {
    const note = "Needs a capacity to simulate.";
    const plain: MetaSchema = {
      ...meta,
      whatif: null,
      capabilities: { ...meta.capabilities, whatif: false, whatif_note: note },
    };
    const calls = mockApi({ "/meta/schema": () => plain });
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    await waitFor(() => {
      expect(download).toHaveBeenCalled();
    });
    expect(sheets().map((s) => s.sheetName)).not.toContain(SHEET.scenarios);
    expect(sheet(SHEET.summary).rows).toContainEqual([
      "Left out",
      `Sheet ${SHEET.scenarios}: ${note}`,
    ]);
    expect(calls.some((c) => c.url.pathname.endsWith("/whatif/scenarios"))).toBe(false);
  });
});

describe("a failed answer", () => {
  it("names what failed and builds nothing", async () => {
    mockApi({
      "/whatif/scenarios": () =>
        new Response(JSON.stringify({ code: "boom", message: "Store is down.", trace_id: "t" }), {
          status: 500,
        }),
    });
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not get Scenarios (Store is down.)");
    expect(download).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: NAME })).toBeEnabled();
  });

  it("reports a workbook that could not be written", async () => {
    mockApi();
    download.mockRejectedValue(new Error("No memory."));
    const user = userEvent.setup();
    renderApp("/");
    await user.click(await button());
    expect(await screen.findByRole("alert")).toHaveTextContent("No memory.");
  });
});
