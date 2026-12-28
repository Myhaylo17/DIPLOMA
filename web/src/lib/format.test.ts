import * as f from "./format";

describe("format", () => {
  it("formats money with a true minus and the hryvnia sign", () => {
    expect(f.money(43177373.75)).toBe("43,177,373.75\u00a0₴");
    expect(f.money(-82726.04, { signed: true })).toBe("−82,726.04\u00a0₴");
    expect(f.money(5492913.24, { signed: true, compact: true })).toBe("+5.49M\u00a0₴");
  });

  it("shows the currency of the active profile, or none", () => {
    f.setCurrency("€");
    expect(f.money(1234.5)).toBe("1,234.50\u00a0€");
    f.setCurrency("");
    expect(f.money(1234.5)).toBe("1,234.50");
  });

  it("never shows a signed zero", () => {
    expect(f.money(-6.5e-9)).toBe("0.00\u00a0₴");
    expect(f.money(6.5e-9, { signed: true })).toBe("0.00\u00a0₴");
    expect(f.percent(-0.00001, { signed: true })).toBe("0.0%");
  });

  it("moves to the next compact unit at the rounding edge", () => {
    expect(f.money(999_999, { compact: true })).toBe("1.00M\u00a0₴");
    expect(f.money(999, { compact: true })).toBe("999\u00a0₴");
  });

  it("shows a ratio for a change against a tiny base and n/m for a non-positive base", () => {
    expect(f.relativeChange(0.1458, 100)).toBe("+14.6%");
    expect(f.relativeChange(359.4, 9835)).toBe("×360");
    expect(f.relativeChange(0.5, -100)).toBe("n/m");
    expect(f.relativeChange(null, 0)).toBe("n/m");
  });

  it("shows the change of a share in percentage points", () => {
    expect(f.changeByUnit(0.0478, "share")).toBe("+4.8\u00a0pp");
    expect(f.changeByUnit(-0.0478, "share")).toBe("−4.8\u00a0pp");
  });

  it("reads the unit of a changed share from the API as percentage points", () => {
    expect(f.byUnit(0.0478, "points", { digits: 2 })).toBe("+4.78\u00a0pp");
    expect(f.byUnit(-0.0478, "points")).toBe("−4.8\u00a0pp");
  });

  it("shows half-open periods with the last day included", () => {
    expect(f.period("2025-12-01", "2026-01-01")).toBe("Dec 2025");
    expect(f.period("2025-12-08", "2025-12-15")).toBe("8–14 Dec 2025");
    expect(f.period("2025-11-20", "2025-12-05")).toBe("20 Nov – 4 Dec 2025");
    expect(f.period("2025-01-01", "2026-01-01")).toBe("1 Jan – 31 Dec 2025");
    expect(f.period("2024-12-20", "2025-01-10")).toBe("20 Dec 2024 – 9 Jan 2025");
  });

  it("does calendar arithmetic without time zones", () => {
    expect(f.addDays("2025-03-31", -1)).toBe("2025-03-30");
    expect(f.addMonths("2026-01-01", -1)).toBe("2025-12-01");
  });

  it("keeps small magnitudes readable", () => {
    expect(f.scientific(0)).toBe("0");
    expect(f.scientific(7.2e-19)).toBe("7.2e−19");
  });
});

describe("axis ticks", () => {
  it.each([
    [9_000_000, "money", "9M\u00a0₴"],
    [9_200_000, "money", "9.2M\u00a0₴"],
    [-10_000_000, "money", "\u221210M\u00a0₴"],
    [0, "money", "0\u00a0₴"],
    [500, "money", "500\u00a0₴"],
    [0.4, "share", "40%"],
    [0.125, "share", "12.5%"],
  ])("%s %s", (value, unit, text) => {
    expect(f.tick(value, unit)).toBe(text);
  });
});

describe("fileSize and count", () => {
  it("shows a limit of whole megabytes without a fraction", () => {
    expect(f.fileSize(26_214_400)).toBe("25 MB");
    expect(f.fileSize(1_258_291)).toBe("1.2 MB");
    expect(f.fileSize(2_147_483_648)).toBe("2 GB");
    expect(f.fileSize(1_610_612_736)).toBe("1.5 GB");
    expect(f.fileSize(2048)).toBe("2 KB");
    expect(f.fileSize(820)).toBe("820 bytes");
  });

  it("puts the noun into the right number", () => {
    expect(f.count(1, "row")).toBe("1 row");
    expect(f.count(1204, "row")).toBe("1,204 rows");
  });
});
