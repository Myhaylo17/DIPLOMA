import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { type Call, fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { timelineOption, versionsOf } from "./charts";

const { pit } = fixtures;
const audits = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/audit/pit"));
const [first] = pit.top_discrepancies;
if (!first) throw new Error("fixture without discrepancies");

describe("PIT audit page", () => {
  it("lets the API choose the period until the link names one", async () => {
    const calls = mockApi();
    renderApp("/pit-audit");
    await screen.findByRole("region", { name: "Verdict" });
    expect(audits(calls)[0]?.url.searchParams.has("period_from")).toBe(false);
    expect(audits(calls)[0]?.url.searchParams.get("top")).toBe("100");
  });

  it("audits the comparison period of a shared link", async () => {
    const calls = mockApi();
    renderApp(
      "/pit-audit?base_from=2025-01-01&base_to=2025-02-01&period_from=2025-02-01&period_to=2025-03-01",
    );
    await screen.findByRole("region", { name: "Verdict" });
    const params = audits(calls)[0]?.url.searchParams;
    expect(params?.get("period_from")).toBe("2025-02-01");
    expect(params?.get("period_to")).toBe("2025-03-01");
    expect(params?.has("base_from")).toBe(false);
  });

  it("says in words which way the past is distorted", async () => {
    mockApi();
    renderApp("/pit-audit");
    const verdict = await screen.findByRole("region", { name: "Verdict" });
    const verb = pit.totals.difference.value > 0 ? "overstates" : "understates";
    expect(within(verdict).getByRole("heading")).toHaveTextContent(verb);
    expect(within(verdict).getByText("SCD2 PIT (Truth)")).toBeInTheDocument();
  });

  it("searches the rows it has and offers a way out of an empty result", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/pit-audit");
    const search = await screen.findByRole("searchbox");
    const value = Object.values(first.key)[0] ?? "";
    const expected = pit.top_discrepancies.filter((r) => Object.values(r.key).includes(value));
    await user.type(search, value.toLowerCase());
    expect(
      screen.getByText(`${expected.length} of ${pit.top_discrepancies.length} rows`),
    ).toBeInTheDocument();
    await user.type(search, "zzz");
    expect(screen.getByText("Nothing found")).toBeInTheDocument();
  });

  it("shows the versions of a picked row", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp("/pit-audit");
    const other = pit.top_discrepancies.find(
      (r) => Object.values(r.key).join() !== Object.values(first.key).join(),
    );
    const name = Object.values(other?.key ?? {}).join(", ");
    const [button] = await screen.findAllByRole("button", { name: `Show versions of ${name}` });
    if (!button) throw new Error("no button");
    await user.click(button);
    await waitFor(() => {
      expect(screen.getByRole("img", { name: new RegExp(`^Versions of ${name}`) })).toBeVisible();
    });
  });
});

describe("validity timeline", () => {
  const key = pit.versions[0]?.key ?? {};
  const versions = versionsOf(pit, key);

  it("takes one key in time order, without gaps", () => {
    expect(versions.length).toBeGreaterThan(1);
    for (let i = 1; i < versions.length; i++) {
      expect(versions[i]?.valid_from).toBe(versions[i - 1]?.valid_to);
    }
  });

  it("draws the rate of the current version as the naive line", () => {
    const current = versions.find((v) => v.is_current);
    const json = JSON.stringify(timelineOption(versions, pit.period).series);
    expect(json).toContain(`"data":[{"yAxis":${current?.rate.value}}]`);
  });
});
