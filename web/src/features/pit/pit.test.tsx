import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { segmentLabel } from "@/state/appContext";
import { type Call, fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import { timelineOption, versionsOf } from "./charts";

const { pit, pitCosts, pitFleet } = fixtures;
const audits = (calls: Call[]) => calls.filter((c) => c.url.pathname.endsWith("/audit/pit"));
/** The recorded list ends with keys where both valuations agree; the page leaves them out. */
const listed = pit.top_discrepancies.filter((r) => Math.abs(r.difference.value) >= 0.005);
const [first] = listed;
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

  it("has a period of its own that leaves the pair of the other pages alone", async () => {
    const calls = mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/pit-audit");
    await screen.findByRole("region", { name: "Verdict" });
    await user.click(screen.getByRole("button", { name: /^Audited period/ }));
    await user.click(await screen.findByRole("button", { name: /^Last 3 months/ }));
    await waitFor(() => {
      expect(audits(calls)).toHaveLength(2);
    });
    const link = new URLSearchParams(router.state.location.search);
    expect(audits(calls)[1]?.url.searchParams.get("period_from")).toBe(link.get("audit_from"));
    expect(audits(calls)[1]?.url.searchParams.get("period_to")).toBe(link.get("audit_to"));
    expect([...link.keys()].sort()).toEqual(["audit_from", "audit_to"]);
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
    const expected = listed.filter((r) => Object.values(r.key).includes(value));
    await user.type(search, value.toLowerCase());
    expect(screen.getByText(`${expected.length} of ${listed.length} rows`)).toBeInTheDocument();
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
    const name = segmentLabel(fixtures.meta, other?.key ?? {});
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
    const json = JSON.stringify(timelineOption(versions, pit.period, "rate").series);
    expect(json).toContain(`"data":[{"yAxis":${current?.rates[0]?.value.value}}]`);
  });

  it("draws the picked rate of a version that has several", () => {
    const own = versionsOf(pitCosts, pitCosts.versions[0]?.key ?? {});
    const current = own.find((v) => v.is_current);
    for (const rate of current?.rates ?? []) {
      const json = JSON.stringify(timelineOption(own, pitCosts.period, rate.id).series);
      expect(json).toContain(`"data":[{"yAxis":${rate.value.value}}]`);
    }
  });
});

const visit = async (audit: string) => {
  mockApi();
  renderApp(`/pit-audit?audit_id=${audit}`);
  return within(await screen.findByRole("region", { name: "Verdict" }));
};

describe("audit of cost rules", () => {
  it("speaks of the value the profile names, not of a rate", async () => {
    const verdict = await visit(pitCosts.audit);
    const heading = verdict.getByRole("heading");
    expect(heading).toHaveTextContent(
      `Applying today's ${pitCosts.label.toLowerCase()} to the past understates ` +
        `${pitCosts.value_label} for`,
    );
    expect(verdict.getByText("version valid on the day of each cost")).toBeInTheDocument();
  });

  it("splits the distortion by cost component and offers each rate", async () => {
    await visit(pitCosts.audit);
    const table = screen.getByRole("table", { name: /cost component/ });
    for (const c of pitCosts.components) {
      expect(within(table).getByText(c.label)).toBeInTheDocument();
    }
    expect(screen.getByRole("combobox", { name: /^Rate:/ })).toBeInTheDocument();
  });
});

describe("audit of attribution", () => {
  it("says what moved although the totals are equal", async () => {
    const verdict = await visit(pitFleet.audit);
    expect(verdict.getByRole("heading")).toHaveTextContent(
      `of the ${pitFleet.value_label} between segments`,
    );
    expect(verdict.getByText("booked elsewhere than today")).toBeInTheDocument();
  });

  it("lists the moves and has no version timeline", async () => {
    await visit(pitFleet.audit);
    const table = screen.getByRole("table", { name: /other keys/ });
    // A header row and one row per move.
    expect(within(table).getAllByRole("row")).toHaveLength(pitFleet.moves.length + 1);
    expect(screen.queryByRole("heading", { name: "Validity timeline" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Show versions of/ })).not.toBeInTheDocument();
  });
});
