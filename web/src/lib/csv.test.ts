import { toCsv } from "./csv";

describe("toCsv", () => {
  it("quotes separators and keeps numbers exact", () => {
    expect(
      toCsv(
        ["a", "b"],
        [
          ['x,"y"', -1.25],
          [null, 3],
        ],
      ),
    ).toBe('a,b\r\n"x,""y""",-1.25\r\n,3');
  });
  it("defuses text that a spreadsheet would run as a formula", () => {
    expect(toCsv(["a"], [["=1+1"]])).toBe("a\r\n'=1+1");
  });
});
