import { QueryClientProvider } from "@tanstack/react-query";
import { Tooltip } from "radix-ui";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createQueryClient } from "@/api/queries";
import { Num } from "@/components/Num";
import { fixtures, mockApi } from "@/test/api";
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
