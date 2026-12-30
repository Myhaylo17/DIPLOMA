import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { MetaSchema } from "@/api/types";
import { fixtures, mockApi } from "@/test/api";
import { choose, renderApp } from "@/test/render";
import { PAGE_LIST, PAGES } from "./pages";

describe("AppShell", () => {
  it("shows the profile, its data label and the health badge from the API", async () => {
    mockApi();
    renderApp();
    await waitFor(() => {
      expect(screen.getByRole("combobox", { name: /^Dataset/ })).toHaveTextContent(
        fixtures.meta.profile.label,
      );
    });
    expect(screen.getAllByText(fixtures.meta.profile.data_label).length).toBeGreaterThan(0);
    expect(await screen.findByText("97.09%")).toBeInTheDocument();
    expect(screen.getByText(/below 98% SLA/)).toBeInTheDocument();
  });

  it("names every page in the browser tab and moves the focus to its heading", async () => {
    mockApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByRole("heading", { level: 1, name: PAGES.overview.label });
    expect(document.title).toMatch(new RegExp(`^${PAGES.overview.label} · `));
    // The first page takes no focus from the start of the document.
    expect(document.body).toHaveFocus();
    await user.click(screen.getByRole("link", { name: PAGES.quality.label }));
    const heading = await screen.findByRole("heading", { level: 1, name: PAGES.quality.label });
    expect(heading).toHaveFocus();
    expect(document.title).toMatch(new RegExp(`^${PAGES.quality.label} · `));
  });

  it("keeps filters in the URL and resets them", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp();
    const [dimension] = fixtures.meta.dimensions;
    if (!dimension) throw new Error("fixture without dimensions");
    const [value = ""] = dimension.values;

    await user.click(
      await screen.findByRole("button", { name: new RegExp(`^${dimension.label}`) }),
    );
    await user.click(screen.getByRole("checkbox", { name: value }));
    expect(new URLSearchParams(router.state.location.search).get("filters")).toBe(
      JSON.stringify({ [dimension.id]: [value] }),
    );
    await user.keyboard("{Escape}");

    await choose(user, "Metric", fixtures.meta.metrics.find((m) => m.id === "profit")?.label ?? "");
    expect(router.state.location.search).toContain("metric_id=profit");

    await user.click(screen.getByRole("button", { name: "Reset Filters" }));
    expect(router.state.location.search).toBe("");
  });

  it("shows the display names of values and keeps the ids in the link", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp();
    const named = fixtures.meta.dimensions.find((d) => Object.keys(d.value_labels).length > 0);
    const [id = "", name = ""] = Object.entries(named?.value_labels ?? {})[1] ?? [];
    await user.click(
      await screen.findByRole("button", { name: new RegExp(`^${named?.label ?? ""}`) }),
    );
    await user.click(screen.getByRole("checkbox", { name: new RegExp(`^${name}`) }));
    const filters = new URLSearchParams(router.state.location.search).get("filters");
    expect(filters).toBe(JSON.stringify({ [named?.id ?? ""]: [id] }));
    await user.keyboard("{Escape}");
    expect(
      screen.getByRole("button", { name: `${named?.label ?? ""} ${name}` }),
    ).toBeInTheDocument();
  });

  it("moves through a drop-down with the keyboard", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp();
    (await screen.findByRole("combobox", { name: /^Metric/ })).focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("listbox")).toBeInTheDocument();
    await user.keyboard("{End}{Enter}");
    const last = fixtures.meta.metrics.at(-1)?.id ?? "";
    expect(router.state.location.search).toContain(`metric_id=${last}`);
  });

  it("knows a page by its address with a trailing slash", async () => {
    mockApi();
    renderApp("/quality/");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Data Quality & Quarantine" }),
    ).toBeInTheDocument();
  });

  it("carries the filters to another page", async () => {
    mockApi();
    const user = userEvent.setup();
    const { router } = renderApp("/?metric_id=profit");
    await user.click(await screen.findByRole("link", { name: /Methods Lab/ }));
    expect(router.state.location).toMatchObject({
      pathname: "/methods",
      search: "?metric_id=profit",
    });
  });

  it("renders another profile without code changes", async () => {
    const other: MetaSchema = {
      ...fixtures.meta,
      profile: { id: "shop", label: "Corner shop", data_label: "Real data" },
      profiles: [{ id: "shop", label: "Corner shop", data_label: "Real data" }],
      dimensions: [{ id: "aisle", label: "Aisle", values: ["Bread", "Milk"], value_labels: {} }],
      metrics: [
        { id: "takings", label: "Takings", unit: "money", kind: "product", factors: [], terms: [] },
      ],
      default_metric: "takings",
      currency: { code: "EUR", symbol: "€" },
      capabilities: {
        whatif: false,
        capacity_cap: false,
        scd2_audit: false,
        whatif_note: "The shop changes its prices too rarely.",
        scd2_audit_note: null,
      },
    };
    mockApi({ "/meta/schema": () => other });
    renderApp("/what-if?profile=shop");
    expect(await screen.findByRole("button", { name: /^Aisle/ })).toBeInTheDocument();
    expect(screen.getAllByText("Real data").length).toBeGreaterThan(0);
    const main = within(screen.getByRole("main"));
    expect(
      main.getByRole("heading", { name: "What-If Simulator is not available for Corner shop" }),
    ).toBeVisible();
    // The reason is the profile's own, and the pages that work are offered.
    expect(main.getByText("The shop changes its prices too rarely.")).toBeVisible();
    expect(main.getByRole("link", { name: /^Overview/ })).toBeVisible();
    expect(main.queryByRole("link", { name: /^SCD2 PIT Audit/ })).not.toBeInTheDocument();
    // The page of releases needs no capability: it stays open on every profile.
    const pages = within(screen.getByRole("navigation", { name: "Pages" }));
    expect(pages.getByRole("link", { name: /^Release Diff/ })).toBeVisible();
    for (const d of fixtures.meta.dimensions) expect(screen.queryByText(d.label)).toBeNull();
  });

  it("leads back from a profile without published data", async () => {
    const [first] = fixtures.meta.profiles;
    const other = { id: "shop", label: "Corner shop", data_label: "Real data" };
    const meta = { ...fixtures.meta, profiles: [...fixtures.meta.profiles, other] };
    mockApi({
      "/meta/schema": ({ url }) =>
        url.searchParams.get("profile") === "shop"
          ? new Response(
              JSON.stringify({
                code: "data_unavailable",
                message: "Not published.",
                trace_id: "t",
              }),
              { status: 422 },
            )
          : meta,
    });
    const user = userEvent.setup();
    const { router } = renderApp(
      "/quality?profile=shop&filters=%7B%22aisle%22%3A%5B%22Bread%22%5D%7D",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Not published.");
    // The switch still knows every profile and where the reader is.
    const profile = await screen.findByRole("combobox", { name: /^Dataset/ });
    await waitFor(() => {
      expect(profile).toHaveTextContent("Corner shop");
    });
    await user.click(screen.getByRole("link", { name: `Open ${first?.label ?? ""}` }));
    // The filters of the other domain are left behind.
    expect(router.state.location).toMatchObject({ pathname: "/quality", search: "" });
    expect(await screen.findByRole("region", { name: "Data Health" })).toBeInTheDocument();
  });

  it("shows the error with its trace id and recovers", async () => {
    let broken = true;
    mockApi({
      "/meta/schema": () =>
        broken
          ? new Response(
              JSON.stringify({ code: "internal_error", message: "Boom.", trace_id: "abc123" }),
              { status: 500 },
            )
          : fixtures.meta,
    });
    const user = userEvent.setup();
    renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent("abc123");
    broken = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(screen.queryByRole("alert")).toBeNull();
    });
  });
});

describe("months that are not complete", () => {
  const spanWith = (left_out_months: MetaSchema["data_span"]["left_out_months"]) => ({
    ...fixtures.meta,
    data_span: { ...fixtures.meta.data_span, left_out_months },
  });

  it("are named with their dates and rows on every page of the data set", async () => {
    mockApi({
      "/meta/schema": () =>
        spanWith([
          { month: "2024-01-01", first_day: "2024-01-02", last_day: "2024-01-31", rows: 60 },
          { month: "2024-12-01", first_day: "2024-12-02", last_day: "2024-12-02", rows: 1 },
        ]),
    });
    const { router } = renderApp("/");
    for (const page of PAGE_LIST) {
      await act(() => router.navigate(page.path));
      const note = await screen.findByRole("region", { name: "Incomplete months" });
      expect(note).toHaveTextContent("2 incomplete months are not part of the monthly figures");
      expect(note).toHaveTextContent("Jan 2024: the file has 60 rows, dated 2 Jan 2024 to 31 Jan");
      expect(note).toHaveTextContent("Dec 2024: the file has 1 row, dated 2 Dec 2024");
      expect(note.closest("[data-print=hide]")).toBeNull();
    }
  });

  it("say nothing when there are none", async () => {
    mockApi();
    renderApp("/");
    await screen.findByText(/^Data version/);
    expect(screen.queryByRole("region", { name: "Incomplete months" })).toBeNull();
  });
});

describe("the head of a printed page", () => {
  const [dimension] = fixtures.meta.dimensions;
  const value = dimension?.values[0] ?? "";
  const filters = `filters=${encodeURIComponent(JSON.stringify({ [dimension?.id ?? ""]: [value] }))}`;
  const head = async (url: string) => {
    mockApi();
    renderApp(url);
    const list = await screen.findByTestId("print-scope");
    const names = [...list.querySelectorAll("dt")].map((e) => e.textContent);
    const values = [...list.querySelectorAll("dd")].map((e) => e.textContent);
    return { list, facts: Object.fromEntries(names.map((n, i) => [n, values[i]])) };
  };

  it("names the data set, both periods, the metric and the filters", async () => {
    const { list, facts } = await head(
      `/?${filters}&base_from=2025-01-01&base_to=2025-02-01&period_from=2025-03-01&period_to=2025-04-01`,
    );
    const { profile } = fixtures.meta;
    expect(facts["Data set"]).toBe(`${profile.label} · ${profile.data_label}`);
    expect(facts["Period"]).toBe("P0 Jan 2025 → P1 Mar 2025");
    expect(facts["Metric"]).toBeTruthy();
    expect(facts["Filters"]).toContain(dimension?.label);
    expect(facts["Filters"]).toContain(value);
    // On paper only: the filter bar says the same on screen.
    expect(list).toHaveClass("hidden", "print:grid");
  });

  it("says that all segments are shown when no filter is set", async () => {
    expect((await head("/")).facts["Filters"]).toBe("None (all segments)");
  });

  it("names the range the page works with, not the pair of other pages", async () => {
    const pair =
      "base_from=2025-01-01&base_to=2025-02-01&period_from=2025-03-01&period_to=2025-04-01";
    const bridge = await head(
      `/tree?view=bridge&bridge_from=2024-01-01&bridge_to=2024-07-01&${pair}`,
    );
    expect(bridge.facts["Period"]).not.toContain("P0");
    expect(bridge.facts["Period"]).toContain("2024");
  });

  it("names the audited period", async () => {
    const { facts } = await head("/pit-audit?audit_from=2024-02-01&audit_to=2024-03-01");
    expect(facts["Period"]).toBe("Feb 2024");
  });

  it("names the dates of the data where a page has no period", async () => {
    const { facts } = await head("/what-if");
    expect(facts["Period"]).toBeUndefined();
    expect(facts["Data from"]).toBe("1 Jan 2023 – 31 Dec 2025");
    expect(facts["Filters"]).toBe("None (all segments)");
  });
});
