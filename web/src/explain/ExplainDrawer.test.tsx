import { QueryClientProvider } from "@tanstack/react-query";
import { Tooltip } from "radix-ui";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createQueryClient } from "@/api/queries";
import { Num } from "@/components/Num";
import { number } from "@/lib/format";
import { valueLabel } from "@/state/appContext";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { ExplainProvider } from "./ExplainDrawer";

const KEY = "decomp:f=a@X,Y+b@Z%2B1:m=x:n=step.0";

function open() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <Tooltip.Provider>
        <ExplainProvider>
          <Num num={{ value: 1532998.39, explain_key: KEY }} unit="money" label="Effect" />
        </ExplainProvider>
      </Tooltip.Provider>
    </QueryClientProvider>,
  );
  return screen.getByRole("button", { name: /^Effect: 1,532,998.39/ });
}

describe("Explain drawer", () => {
  it("opens from the keyboard, encodes the key and gives focus back", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    const button = open();
    await user.tab();
    expect(button).toHaveFocus();
    await user.keyboard("{Enter}");

    const drawer = await screen.findByRole("dialog", { name: fixtures.explain.title });
    expect(calls[0]?.url.pathname).toBe(`/api/v1/lineage/explain/${encodeURIComponent(KEY)}`);
    expect(drawer).toHaveTextContent(fixtures.explain.formula);
    expect(drawer).toHaveTextContent("Generated SQL");
    expect(drawer).toContainElement(document.activeElement as HTMLElement);

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(button).toHaveFocus();
  });

  it("starts with the verdict and keeps the proof one click away", async () => {
    mockApi();
    const user = userEvent.setup();
    await user.click(open());
    await screen.findByRole("dialog", { name: fixtures.explain.title });
    const verdict = screen.getByTestId("explain-verdict");
    expect(verdict).toHaveTextContent("Computed from the data");
    const proof = screen.getByTestId("explain-proof");
    expect(proof).not.toHaveAttribute("open");
    expect(proof).toHaveTextContent(fixtures.explain.formula);
    await user.click(screen.getByText("Technical proof"));
    expect(proof).toHaveAttribute("open");
    const sql = fixtures.explain.queries[0];
    await user.click(screen.getByRole("button", { name: `Copy SQL of ${sql?.name ?? "?"}` }));
    expect(await navigator.clipboard.readText()).toBe(sql?.sql);
  });

  it("names a number by the record of the page it stands in, never by its address", async () => {
    const { simulate, meta } = fixtures;
    const node = "elasticity.0.ci_low";
    mockApi({
      "/lineage/explain": () => ({
        ...fixtures.explain,
        kind: "whatif",
        node,
        title: `What-If: ${node}`,
      }),
    });
    const user = userEvent.setup();
    renderApp("/what-if");
    const row = simulate.elasticity[0];
    const heading = await screen.findByRole("heading", { name: "Estimated elasticities" });
    const table = heading.closest("section");
    if (!table) throw new Error("no panel");
    const low = number(row?.ci95_low.value ?? NaN, { digits: 2 });
    await user.click(within(table).getAllByText(low)[0] as HTMLElement);
    const group = valueLabel(
      meta,
      meta.dimensions.find((d) => d.values.includes(row?.group ?? ""))?.id ?? "",
      row?.group ?? "",
    );
    expect(
      await screen.findByRole("dialog", {
        name: `Elasticity of ${group}, 95% interval, lower bound`,
      }),
    ).toHaveTextContent("Model estimate");
  });

  // The API used to call days money and to leave ratios without a unit (audit H1).
  it.each([
    [234_234, "days", "234,234 days"],
    [0.970871, "share", "97.09%"],
    [0.1464, "share", "14.64%"],
    [-0.0123, "points", "−1.23 pp"],
    [2.4e-15, null, "2.4e−15"],
  ])("shows %d in the unit %s of the page", async (value, unit, text) => {
    mockApi({ "/lineage/explain": () => ({ ...fixtures.explain, value, unit }) });
    const user = userEvent.setup();
    await user.click(open());
    const drawer = await screen.findByRole("dialog", { name: fixtures.explain.title });
    expect(drawer).toHaveTextContent(text);
  });

  it("shows an API error inside the drawer", async () => {
    mockApi({
      "/lineage/explain": () =>
        new Response(
          JSON.stringify({ code: "unknown_node", message: "No such number.", trace_id: "t-1" }),
          { status: 404 },
        ),
    });
    const user = userEvent.setup();
    await user.click(open());
    expect(await screen.findByRole("alert")).toHaveTextContent("t-1");
  });
});

describe("Num", () => {
  it("adds arrow and sign, and does not judge a neutral change", () => {
    mockApi();
    const { container } = render(
      <>
        <Num num={{ value: -5, explain_key: "k" }} unit="money" direction="good-up" />
        <Num num={{ value: -5, explain_key: "k" }} unit="money" direction="neutral" />
        <Num num={{ value: 0.001, explain_key: "k" }} unit="money" direction="good-up" />
      </>,
    );
    const [bad, neutral, zero] = [...container.querySelectorAll("button")];
    expect(bad).toHaveTextContent("▼−5.00");
    expect(bad).toHaveClass("text-negative");
    expect(neutral).toHaveTextContent("▼−5.00");
    expect(neutral).not.toHaveClass("text-negative");
    expect(zero).toHaveTextContent("•0.00");
  });

  it("is plain text without a number", () => {
    render(<Num num={null} unit="money" />);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("—")).toBeInTheDocument();
  });
});
