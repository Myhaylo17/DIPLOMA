/** What an Excel report says about its numbers must be true for exactly these numbers. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { downloadReport, type Report } from "@/lib/excel";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";

vi.mock("@/lib/excel", { spy: true });

const { meta, simulate, decomposition } = fixtures;
const download = vi.mocked(downloadReport);
const facts = () => Object.fromEntries((download.mock.lastCall?.[0] as Report).facts);
const [dimension] = meta.dimensions;
const filters = encodeURIComponent(
  JSON.stringify({ [dimension?.id ?? ""]: [dimension?.values[0] ?? ""] }),
);
const panelOf = async (title: string | RegExp) => {
  const heading = await screen.findByRole("heading", { name: title });
  return within(heading.closest(".panel") as HTMLElement);
};

beforeEach(() => {
  download.mockReset();
  download.mockResolvedValue();
});

describe("origin of a report", () => {
  it("cannot be exported while the rows belong to the previous filters", async () => {
    const [, other] = meta.zero_modes;
    let release: () => void = () => undefined;
    const slow = new Promise<void>((resolve) => (release = resolve));
    mockApi({
      "/decomposition": async ({ url }) => {
        if (url.searchParams.get("zero_mode") === other?.id) await slow;
        return decomposition;
      },
    });
    const user = userEvent.setup();
    renderApp("/tree");
    const button = await screen.findByRole("button", { name: "Export Excel" });
    expect(button).toBeEnabled();
    await user.click(screen.getByRole("radio", { name: other?.label ?? "" }));
    expect(button).toBeDisabled();
    release();
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    await user.click(button);
    expect(facts()["Zero segments"]).toBe(other?.label);
  });

  it("does not claim the filters of the page for a model fitted on everything", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp(`/what-if?filters=${filters}`);
    const panel = await panelOf("Estimated elasticities");
    await user.click(panel.getByRole("button", { name: "Export Excel" }));
    expect(facts()["Filters"]).toBe("None (all segments)");
  });

  it("names the scenario and the reaction of customers behind the tornado", async () => {
    mockApi({ "/whatif/simulate": () => ({ ...simulate, use_elasticity: false }) });
    const user = userEvent.setup();
    renderApp(`/what-if?elasticity=0&filters=${filters}`);
    const panel = await panelOf(/^Tornado/);
    await user.click(panel.getByRole("button", { name: /^Show as table/ }));
    await user.click(panel.getByRole("button", { name: "Export Excel" }));
    expect(facts()["Elasticity"]).toBe("Off");
    expect(facts()["Filters"]).toContain(dimension?.label);
  });

  it("names the version of the exported answer and asks for the new run", async () => {
    const calls = mockApi({
      "/decomposition": () => ({ ...decomposition, data_version: "newer" }),
    });
    const user = userEvent.setup();
    renderApp("/tree");
    await user.click(await screen.findByRole("button", { name: "Export Excel" }));
    // The run of the old version is not claimed for the new numbers.
    expect(facts()["Data version"]).toBe("newer");
    await waitFor(() => {
      expect(calls.filter((c) => c.url.pathname.endsWith("/health")).length).toBeGreaterThan(1);
    });
  });
});
