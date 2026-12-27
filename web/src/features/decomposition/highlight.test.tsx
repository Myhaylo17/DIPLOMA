import { act, render, screen } from "@testing-library/react";
import { createHighlight, useHighlight, type HighlightStore } from "./highlight";

describe("highlight shared by the tree and the waterfall", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("does not go out while the pointer crosses the gap between two nodes", () => {
    const store = createHighlight(80);
    const seen: (string | null)[] = [];
    store.subscribe(() => seen.push(store.get()));
    store.set("a");
    store.set(null);
    vi.advanceTimersByTime(40);
    store.set("b");
    vi.advanceTimersByTime(500);
    expect(seen).toEqual(["a", "b"]);
    store.set(null);
    vi.advanceTimersByTime(80);
    expect(seen).toEqual(["a", "b", null]);
  });

  it("draws again only the component whose state changes", () => {
    const store = createHighlight();
    const drawn = { a: 0, b: 0, c: 0 };
    function Node({ id, of }: { id: keyof typeof drawn; of: HighlightStore }) {
      drawn[id] += 1;
      return <p>{`${id}:${useHighlight(of, (factor) => (factor === id ? "on" : "off"))}`}</p>;
    }
    render(
      <>
        <Node id="a" of={store} />
        <Node id="b" of={store} />
        <Node id="c" of={store} />
      </>,
    );
    act(() => {
      store.set("a");
    });
    expect(screen.getByText("a:on")).toBeInTheDocument();
    expect(drawn).toEqual({ a: 2, b: 1, c: 1 });
  });
});
