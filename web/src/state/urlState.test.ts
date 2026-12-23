import { encodeFilters, encodeLevers, parseFilters, parseLevers } from "./urlState";

describe("filters in the URL", () => {
  it("round-trips in a stable order", () => {
    const text = encodeFilters({ b: ["2", "1"], a: ["x"] });
    expect(text).toBe('{"a":["x"],"b":["1","2"]}');
    expect(parseFilters(text ?? null)).toEqual({ a: ["x"], b: ["1", "2"] });
  });
  it("drops empty selections", () => {
    expect(encodeFilters({ a: [] })).toBeUndefined();
  });
  it.each(["{", "[]", '{"a":[]}', '{"a":"x"}', '{"a":[1]}'])("rejects %s", (text) => {
    expect(parseFilters(text)).toBeNull();
  });
});

describe("levers in the URL", () => {
  it("drops zeros and sorts keys", () => {
    expect(encodeLevers({ b: { y: 0.1, x: 0 }, a: { "*": 0 } })).toBe('{"b":{"y":0.1}}');
    expect(encodeLevers({ a: { x: 0 } })).toBeUndefined();
  });
  it("ignores malformed values", () => {
    expect(parseLevers('{"a":{"x":"1","y":0.2}}')).toEqual({ a: { y: 0.2 } });
    expect(parseLevers("oops")).toEqual({});
  });
});
