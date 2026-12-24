import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { LineageResponse } from "@/api/types";
import { mockApi } from "@/test/api";
import graph from "@/test/fixtures/lineage.json";
import impact from "@/test/fixtures/lineage_impact.json";
import { renderApp } from "@/test/render";
import { layout, neighbour, NODE } from "./layout";

const lineage = graph as unknown as LineageResponse;
const impacted = impact as unknown as LineageResponse;
const table = lineage.nodes.find((n) => n.id === impacted.impact_of);
if (!table) throw new Error("fixture without the impact node");

const serve = () =>
  mockApi({
    "/lineage": ({ url }) => (url.searchParams.has("impact") ? impacted : lineage),
  });
const node = (id: string) => screen.findByTestId(`lineage-node-${id}`);

describe("layout", () => {
  const placed = layout(lineage.nodes, lineage.edges);

  it("puts every node into the column of its layer, left to right", () => {
    expect(placed.nodes).toHaveLength(lineage.nodes.length);
    expect(placed.headers.map((h) => h.title)).toEqual([
      "Raw",
      "Bronze",
      "DQ Gate",
      "Silver · DQ results",
      "Gold",
      "Metrics",
    ]);
  });

  it("puts a quality result no further left than what it reads", () => {
    const at = new Map(placed.nodes.map((p) => [p.node.id, p]));
    const left = lineage.edges.filter((e) => {
      const target = at.get(e.target);
      return target?.node.layer === "dq" && target.x < (at.get(e.source)?.x ?? 0);
    });
    expect(left).toEqual([]);
  });

  it("does not let two nodes overlap", () => {
    for (const a of placed.nodes) {
      const clash = placed.nodes.filter(
        (b) => b !== a && b.x === a.x && Math.abs(b.y - a.y) < NODE.height,
      );
      expect(clash).toEqual([]);
    }
  });
});

describe("Data Lineage & Schema page", () => {
  it("draws the graph and the profile, which cannot be edited", async () => {
    serve();
    renderApp("/lineage");
    for (const n of lineage.nodes) expect(await node(n.id)).toBeInTheDocument();
    expect(screen.getByText("Read-only")).toBeInTheDocument();
    expect(screen.getByLabelText("Profile definition, read-only")).toHaveTextContent("dimensions:");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("shows the columns of a chosen node and keeps it in the link", async () => {
    // jsdom has no stylesheet: React Flow's inline `pointer-events: none` on the node wrapper is
    // not undone by the class of the button. The browser test clicks for real.
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const calls = serve();
    const { router } = renderApp("/lineage");
    await user.click(await node(table.id));
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("node")).toBe(table.id);
    });
    const schema = screen.getByRole("table", { name: `Columns of ${table.label}` });
    const [, ...rows] = within(schema).getAllByRole("row");
    const names = rows.map((r) => r.querySelector("span")?.textContent.replace(/key$/, ""));
    expect(names).toEqual(table.columns.map((c) => c.name));
    expect(within(schema).getAllByText("key")).toHaveLength(table.key.length);
    await waitFor(() => {
      expect(calls.some((c) => c.url.searchParams.get("impact") === table.id)).toBe(true);
    });
  });

  it("does not claim that nothing depends on a node while the answer is unknown", async () => {
    const error = {
      code: "invalid_request",
      message: "The dependencies could not be read.",
      trace_id: "t-1",
    };
    mockApi({
      "/lineage": ({ url }) =>
        url.searchParams.has("impact")
          ? new Response(JSON.stringify(error), { status: 422 })
          : lineage,
    });
    renderApp(`/lineage?node=${table.id}&impact=1`);
    expect(await screen.findByText(error.message)).toBeInTheDocument();
    expect(screen.queryByText("Nothing is built from", { exact: false })).not.toBeInTheDocument();
  });

  it("lists what a change would reach in Impact Mode", async () => {
    serve();
    renderApp(`/lineage?node=${table.id}&impact=1`);
    expect(
      await screen.findByText(`affects ${impacted.impacted.length}`, { exact: false }),
    ).toBeInTheDocument();
    const [first] = impacted.impacted;
    expect(await node(first ?? "")).toHaveAttribute("data-state", "impacted");
    const unrelated = lineage.nodes.find(
      (n) => n.id !== table.id && !impacted.impacted.includes(n.id),
    );
    expect(await node(unrelated?.id ?? "")).toHaveAttribute("data-state", "dimmed");
  });
});

describe("the graph by keyboard", () => {
  const { nodes } = layout(lineage.nodes, lineage.edges);

  it("leads the arrow keys inside a column, to the next column and to both ends", () => {
    const [first] = nodes;
    if (!first) throw new Error("no nodes");
    const right = nodes.find((p) => p.node.id === neighbour(nodes, first.node.id, "ArrowRight"));
    expect(right?.x).toBeGreaterThan(first.x);
    expect(neighbour(nodes, right?.node.id ?? "", "ArrowLeft")).toBeTruthy();
    const below = nodes.find((p) => p.node.id === neighbour(nodes, first.node.id, "ArrowDown"));
    expect(below?.x).toBe(first.x);
    expect(neighbour(nodes, below?.node.id ?? "", "ArrowUp")).toBe(first.node.id);
    expect(neighbour(nodes, first.node.id, "ArrowUp")).toBeNull();
    expect(neighbour(nodes, first.node.id, "ArrowLeft")).toBeNull();
    expect(neighbour(nodes, first.node.id, "End")).toBe(nodes.at(-1)?.node.id);
    expect(neighbour(nodes, first.node.id, "Enter")).toBeNull();
    // Every node is reached by the arrows from the first one.
    const seen = new Set([first.node.id]);
    for (const id of seen) {
      for (const key of ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"]) {
        const next = neighbour(nodes, id, key);
        if (next) seen.add(next);
      }
    }
    expect(seen.size).toBe(nodes.length);
  });

  it("is one stop of the Tab key, and the stop follows the arrows", async () => {
    serve();
    const user = userEvent.setup();
    renderApp("/lineage");
    const first = await node(nodes[0]?.node.id ?? "");
    const stops = () =>
      screen.getAllByTestId(/^lineage-node-/).filter((n) => n.getAttribute("tabindex") === "0");
    expect(stops()).toEqual([first]);
    first.focus();
    await user.keyboard("{ArrowRight}");
    const next = await node(neighbour(nodes, nodes[0]?.node.id ?? "", "ArrowRight") ?? "");
    expect(next).toHaveFocus();
    expect(stops()).toEqual([next]);
  });
});
