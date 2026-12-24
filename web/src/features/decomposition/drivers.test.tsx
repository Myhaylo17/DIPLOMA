import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { valueLabel } from "@/state/appContext";
import { driverRows, yearEarlier } from "./DriversPanel";

const { decomposition: d, decompositionSum: sum, meta } = fixtures;

const panel = async () =>
  (await screen.findByRole("heading", { name: "What changed" })).closest("section") as HTMLElement;

describe("change drivers", () => {
  it.each([
    ["product metric", d],
    ["sum metric", sum],
  ])("rows of a factor and dimension add up to the factor: %s", (_name, data) => {
    const rows = driverRows(data.drivers);
    for (const driver of data.drivers) {
      for (const group of driver.groups) {
        const own = rows.filter((r) => r.driver === driver && r.group === group);
        const total = own.reduce((t, r) => t + r.effect.value, 0);
        expect(total).toBeCloseTo(driver.effect.value, 2);
      }
    }
  });

  it("offers the year before only for adjacent months that the data cover", () => {
    const last = meta.data_span.last_month;
    const pair = {
      base_from: "2025-11-01",
      base_to: "2025-12-01",
      period_from: "2025-12-01",
      period_to: "2026-01-01",
    };
    expect(last >= pair.base_from).toBe(true);
    expect(yearEarlier(meta, pair)).toEqual({
      ...pair,
      base_from: "2024-12-01",
      base_to: "2025-01-01",
    });
    expect(yearEarlier(meta, { ...pair, base_from: "2025-10-01" })).toBeNull();
    const { first_month } = meta.data_span;
    const short = { ...meta, data_span: { ...meta.data_span, first_month: "2025-01-01" } };
    expect(first_month < short.data_span.first_month).toBe(true);
    expect(yearEarlier(short, pair)).toBeNull();
  });

  it("filters by a picked value and takes the filter to the simulator", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/tree");
    const group = d.drivers.find((x) => x.groups.length > 0)?.groups[0];
    const value = group?.values[0]?.value ?? "";
    const text = valueLabel(meta, group?.dimension ?? "", value);
    const [button] = await within(await panel()).findAllByRole("button", {
      name: `Filter by ${group?.label ?? ""}: ${text}`,
    });
    if (!button) throw new Error("no value to pick");
    await user.click(button);
    const filters = JSON.stringify({ [group?.dimension ?? ""]: [value] });
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("filters")).toBe(filters);
    });
    const link = within(await panel()).getByRole("link", { name: /Simulate/ });
    const target = new URL(link.getAttribute("href") ?? "", "http://localhost");
    expect(target.searchParams.get("filters")).toBe(filters);
  });

  it("ranks no value of a factor with one value for the whole selection", async () => {
    const shared = d.drivers.find((x) => x.shared);
    if (!shared) throw new Error("fixture without a shared factor");
    expect(shared.groups).toEqual([]);
    mockApi();
    const user = userEvent.setup();
    renderApp("/tree");
    const more = within(await panel()).queryByRole("button", { name: /^Show all/ });
    if (more) await user.click(more);
    const heading = within(await panel()).getByRole("heading", {
      level: 3,
      name: new RegExp(`^${shared.label}`),
    });
    const item = heading.closest("li") as HTMLElement;
    expect(item).toHaveTextContent(/One value for the whole selection\. Filter by a value/);
    expect(within(item).queryByRole("button", { name: /^Filter by/ })).not.toBeInTheDocument();
    // The table by segment keeps the arithmetic and says how to read it.
    expect(screen.getByTestId("shared-factors")).toHaveTextContent(
      new RegExp(`${shared.label}.*does not show where the value changed`),
    );
  });

  it("has no way to the simulator in a profile without one", async () => {
    mockApi({
      "/meta/schema": () => ({
        ...meta,
        whatif: null,
        capabilities: { ...meta.capabilities, whatif: false },
      }),
    });
    renderApp("/tree");
    expect(within(await panel()).queryByRole("link", { name: /Simulate/ })).toBeNull();
  });

  it("shows the largest factors first and the rest on demand", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp(`/tree?metric_id=${sum.metric_id}`);
    const headings = async () => within(await panel()).getAllByRole("heading", { level: 3 });
    expect(sum.drivers.length).toBeGreaterThan(3);
    const before = await headings();
    expect(before.length).toBeLessThan(sum.drivers.length);
    await user.click(screen.getByRole("button", { name: /^Show all/ }));
    expect(await headings()).toHaveLength(sum.drivers.length);
  });

  it("says that nothing moved instead of ranking zeros", async () => {
    mockApi({ "/decomposition": () => ({ ...d, drivers: [] }) });
    renderApp("/tree");
    expect(await screen.findByText("No factor moved between the periods.")).toBeInTheDocument();
  });

  it("names the two largest factors on the first page with a way to all of them", async () => {
    mockApi();
    renderApp("/");
    const box = await panel();
    for (const driver of d.drivers.slice(0, 2)) {
      expect(await within(box).findByText(driver.label)).toBeInTheDocument();
    }
    const link = within(box).getByRole("link", { name: "See all change drivers" });
    expect(link.getAttribute("href")).toMatch(/^\/tree\?/);
  });
});
