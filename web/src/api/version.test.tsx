/** A database published while a tab is open: the tab must end on one version (M11). */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { createQueryClient } from "./queries";

const { meta, health, overview, decomposition, explain, quality } = fixtures;
const NEW = "feedfacefeedface";

/** The API before and after a publication. */
function publishable() {
  let version = meta.data_version;
  const at = <T extends object>(body: T) => ({ ...body, data_version: version });
  const calls = mockApi({
    "/meta/schema": () => at(meta),
    "/health": () => at(health),
    "/overview": () => at(overview),
    "/decomposition": () => at(decomposition),
    "/lineage/explain": () => at(explain),
    "/quality/summary": () => at(quality),
  });
  return {
    calls,
    publish: () => {
      version = NEW;
    },
  };
}
const count = (calls: { url: URL }[], path: string) =>
  calls.filter((c) => c.url.pathname.endsWith(path)).length;

describe("new data in an open tab", () => {
  it("refreshes the page behind the drawer and says so in both places", async () => {
    const api = publishable();
    const user = userEvent.setup();
    renderApp("/");
    await screen.findByRole("region", { name: "Summary" });
    await screen.findByRole("link", { name: "See all change drivers" });
    expect(screen.getByRole("status", { name: "Data update" })).toBeEmptyDOMElement();

    api.publish();
    const summary = screen.getByRole("region", { name: "Summary" });
    await user.click(within(summary).getAllByRole("button")[0] as HTMLElement);
    const drawer = await screen.findByTestId("explain-drawer");
    expect(await within(drawer).findByText(/New data were published/)).toBeInTheDocument();
    await waitFor(() => {
      expect(count(api.calls, "/overview")).toBe(2);
      expect(count(api.calls, "/decomposition")).toBe(2);
      expect(count(api.calls, "/meta/schema")).toBe(2);
      expect(count(api.calls, "/health")).toBe(2);
    });
    await user.keyboard("{Escape}");
    const note = screen.getByRole("status", { name: "Data update" });
    expect(note).toHaveTextContent(NEW);
    await user.click(within(note).getByRole("button", { name: "Dismiss" }));
    expect(note).toBeEmptyDOMElement();
    // It settles: no answer keeps asking for another one.
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(count(api.calls, "/overview")).toBe(2);
  });

  it("notices new data when the reader comes back to the tab", async () => {
    const api = publishable();
    renderApp("/");
    await screen.findByRole("region", { name: "Summary" });
    api.publish();
    act(() => {
      window.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => {
      expect(count(api.calls, "/overview")).toBe(2);
    });
    expect(screen.getByRole("status", { name: "Data update" })).toHaveTextContent(NEW);
  });

  it("does nothing when the same data are published again", async () => {
    const { calls } = publishable();
    renderApp("/");
    await screen.findByRole("region", { name: "Summary" });
    act(() => {
      window.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => {
      expect(count(calls, "/health")).toBe(2);
    });
    expect(count(calls, "/overview")).toBe(1);
    expect(screen.getByRole("status", { name: "Data update" })).toBeEmptyDOMElement();
  });

  it("stops asking when the answers keep disagreeing", async () => {
    const calls = mockApi({ "/decomposition": () => ({ ...decomposition, data_version: NEW }) });
    renderApp("/");
    await screen.findByRole("region", { name: "Summary" });
    await act(() => new Promise((resolve) => setTimeout(resolve, 200)));
    expect(count(calls, "/overview")).toBeLessThanOrEqual(4);
    expect(count(calls, "/decomposition")).toBeLessThanOrEqual(4);
  });

  it("drops old answers of the same profile only, the saved scenarios with them", async () => {
    const client = createQueryClient();
    const put = (key: unknown[], data: unknown) => client.setQueryData(key, data);
    put(["meta", undefined], { ...meta, data_version: "a" });
    put(["overview", { metric_id: "x" }], { data_version: "a" });
    put(["scenarios", undefined], { scenarios: [] });
    put(["overview", { metric_id: "x", profile: "other" }], { data_version: "other-1" });
    put(["scenarios", "other"], { scenarios: [] });
    put(["benchmarks", undefined], { experiments: [] });
    // A link may name the default profile, and an explain key always does.
    await client.query({
      queryKey: ["explain", `decomp:m=x:p=${meta.profile.id}:n=change`],
      queryFn: () => Promise.resolve({ data_version: "b" }),
    });
    const has = (key: unknown[]) => client.getQueryData(key) !== undefined;
    expect(has(["overview", { metric_id: "x" }])).toBe(false);
    expect(has(["scenarios", undefined])).toBe(false);
    expect(has(["overview", { metric_id: "x", profile: "other" }])).toBe(true);
    expect(has(["scenarios", "other"])).toBe(true);
    expect(has(["benchmarks", undefined])).toBe(true);
  });
});
