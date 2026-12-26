/** Renaming and deleting saved scenarios on both pages that list them (A-030). */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Scenario } from "@/api/types";
import { type Call, fixtures, mockApi } from "@/test/api";
import { renderApp } from "@/test/render";
import openapi from "../../../../docs/openapi.json";
import { NAME_MAX } from "./rerun";

const { simulate, meta } = fixtures;
const [lever] = meta.whatif?.levers ?? [];
if (!lever) throw new Error("fixture without levers");
const key = meta.dimensions.find((d) => d.id === lever.by)?.values[0] ?? "";

const saved = (id: string, day: number): Scenario => ({
  id,
  name: `Plan ${id}`,
  profile: meta.profile.id,
  created_at: `2026-03-0${day}T10:00:00+00:00`,
  data_version: simulate.data_version,
  stale: false,
  levers: { [lever.id]: { [key]: day / 100 } },
  use_elasticity: true,
  filters: {},
  result: simulate,
});

const error = (status: number, code: string, message: string) =>
  new Response(JSON.stringify({ code, message, trace_id: "t" }), { status });
const GONE = () => error(404, "unknown_scenario", "The profile has no such scenario.");

interface Options {
  /** Answers a change instead of the store. */
  answer?: (call: Call) => Response | Promise<Response> | null;
}

/** A store behind the real routes: it changes only when a request does. */
function store(ids: string[], { answer }: Options = {}) {
  let list = ids.map((id, i) => saved(id, i + 1));
  const one =
    (id: string) =>
    async (call: Call): Promise<unknown> => {
      const refused = await answer?.(call);
      if (refused) return refused;
      const found = list.find((s) => s.id === id);
      if (!found) return GONE();
      if (call.init?.method === "DELETE") {
        list = list.filter((s) => s.id !== id);
        return new Response(null, { status: 204 });
      }
      const { name } = JSON.parse(call.init?.body as string) as { name: string };
      if (list.some((s) => s.name === name && s.id !== id)) {
        return error(409, "scenario_name_exists", "A scenario with this name already exists.");
      }
      const next = { ...found, name };
      list = list.map((s) => (s.id === id ? next : s));
      return next;
    };
  const calls = mockApi({
    "/whatif/scenarios": () => ({ scenarios: list }),
    ...Object.fromEntries(ids.map((id) => [`/whatif/scenarios/${id}`, one(id)])),
  });
  return {
    changes: () => calls.filter((c) => ["PATCH", "DELETE"].includes(c.init?.method ?? "")),
    lists: () => calls.filter((c) => c.url.pathname.endsWith("/whatif/scenarios")).length,
    /** Somebody else deletes it. */
    lose: (id: string) => {
      list = list.filter((s) => s.id !== id);
    },
  };
}

const button = (name: string) => screen.findByRole("button", { name });
const compared = (router: ReturnType<typeof renderApp>["router"]) =>
  new URLSearchParams(router.state.location.search).get("compare");

describe("renaming a scenario", () => {
  it("starts in the field, sends the new name and keeps the scenario in the comparison", async () => {
    const user = userEvent.setup();
    const { changes } = store(["one", "two"]);
    const { router } = renderApp("/scenarios?compare=two");
    await user.click(await button("Rename Plan two"));
    const field = screen.getByRole("textbox", { name: "Name" });
    expect(field).toHaveFocus();
    expect(field).toHaveValue("Plan two");
    expect(field).toHaveAttribute("maxlength", String(NAME_MAX));
    expect(NAME_MAX).toBe(openapi.components.schemas.ScenarioRename.properties.name.maxLength);

    // The old name is selected, so typing replaces it.
    await user.keyboard("  Spring offer  {Enter}");
    expect(await screen.findByText("“Plan two” is now called “Spring offer”.")).toHaveAttribute(
      "role",
      "status",
    );
    expect(changes().map((c) => [c.init?.method, c.url.pathname, c.init?.body])).toEqual([
      ["PATCH", "/api/v1/whatif/scenarios/two", JSON.stringify({ name: "Spring offer" })],
    ]);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Scenario A: Spring offer" })).toBeInTheDocument();
    expect(screen.queryByText("Plan two")).not.toBeInTheDocument();
    expect(compared(router)).toBe("two");
    await waitFor(async () => {
      expect(await button("Rename Spring offer")).toHaveFocus();
    });
  });

  it("closes on Escape without a request and gives the focus back", async () => {
    const user = userEvent.setup();
    const { changes } = store(["one"]);
    renderApp("/scenarios");
    await user.click(await button("Rename Plan one"));
    await user.keyboard("Something else{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(async () => {
      expect(await button("Rename Plan one")).toHaveFocus();
    });
    expect(changes()).toEqual([]);
  });

  it("asks nothing for the same name and offers nothing for a blank one", async () => {
    const user = userEvent.setup();
    const { changes } = store(["one"]);
    renderApp("/scenarios");
    await user.click(await button("Rename Plan one"));
    await user.keyboard("   ");
    expect(screen.getByRole("button", { name: "Rename" })).toBeDisabled();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.clear(screen.getByRole("textbox", { name: "Name" }));
    await user.keyboard("Plan one{Enter}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(changes()).toEqual([]);
  });

  it("says next to the field that the name is taken, and takes another one", async () => {
    const user = userEvent.setup();
    const { changes } = store(["one", "two"]);
    renderApp("/scenarios");
    await user.click(await button("Rename Plan two"));
    await user.keyboard("Plan one{Enter}");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("A scenario with this name already exists.");
    const field = screen.getByRole("textbox", { name: "Name" });
    expect(field).toHaveFocus();
    expect(field).toBeInvalid();
    expect(field.getAttribute("aria-describedby")).toContain(alert.id);

    await user.type(field, " again");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.keyboard("{Enter}");
    expect(await screen.findByText(/is now called/)).toBeInTheDocument();
    expect(changes()).toHaveLength(2);
  });

  it("shows why the API does not accept a name", async () => {
    const user = userEvent.setup();
    store(["one"], {
      answer: () =>
        error(422, "invalid_request", "A scenario name cannot contain control characters."),
    });
    renderApp("/scenarios");
    await user.click(await button("Rename Plan one"));
    await user.keyboard("Odd{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("control characters");
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveFocus();
  });

  it("refreshes the list when the scenario was deleted elsewhere", async () => {
    const user = userEvent.setup();
    const { lose, lists } = store(["one", "two"]);
    const { router } = renderApp("/scenarios?compare=one,two");
    await user.click(await button("Rename Plan two"));
    lose("two");
    const before = lists();
    await user.keyboard("Late{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(/“Plan two” no longer exists/);
    await waitFor(() => {
      expect(compared(router)).toBe("one");
    });
    expect(lists()).toBeGreaterThan(before);
    await user.click(screen.getByRole("button", { name: "Back to the list" }));
    expect(screen.queryByText("Plan two")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole("group", { name: "Saved scenarios" })).toHaveFocus();
    });
  });
});

describe("deleting a scenario", () => {
  it("names it, waits for the answer and starts at the safe button", async () => {
    const user = userEvent.setup();
    const { changes } = store(["one", "two"]);
    renderApp("/scenarios");
    await user.click(await button("Delete Plan two"));
    const question = screen.getByRole("alertdialog", { name: "Delete scenario?" });
    expect(question).toHaveAccessibleDescription(/“Plan two” will be deleted.*cannot be undone/);
    expect(within(question).getByRole("button", { name: "Cancel" })).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    await waitFor(async () => {
      expect(await button("Delete Plan two")).toHaveFocus();
    });
    await user.click(await button("Delete Plan two"));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(changes()).toEqual([]);
  });

  it("takes it out of the list, the comparison and the link, and says so", async () => {
    const user = userEvent.setup();
    const { changes } = store(["one", "two", "three"]);
    const { router } = renderApp("/scenarios?compare=one,two");
    await user.click(await button("Delete Plan two"));
    await user.click(screen.getByRole("button", { name: "Delete scenario" }));
    expect(await screen.findByText("“Plan two” was deleted.")).toHaveAttribute("role", "status");
    expect(changes().map((c) => [c.init?.method, c.url.pathname])).toEqual([
      ["DELETE", "/api/v1/whatif/scenarios/two"],
    ]);
    await waitFor(() => {
      expect(compared(router)).toBe("one");
    });
    expect(screen.queryByText("Plan two")).not.toBeInTheDocument();
    expect(screen.getByText("Baseline vs A")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole("group", { name: "Saved scenarios" })).toHaveFocus();
    });
  });

  it("leaves the empty page, the message and the focus after the last one", async () => {
    const user = userEvent.setup();
    store(["one"]);
    const { router } = renderApp("/scenarios?compare=one");
    await user.click(await button("Delete Plan one"));
    await user.click(screen.getByRole("button", { name: "Delete scenario" }));
    expect(await screen.findByText("No saved scenarios yet")).toBeInTheDocument();
    expect(screen.getByText("“Plan one” was deleted.")).toBeInTheDocument();
    expect(compared(router)).toBeNull();
    await waitFor(() => {
      expect(screen.getByRole("group", { name: "Saved scenarios" })).toHaveFocus();
    });
  });

  it("sends one request for two quick clicks and cannot be closed meanwhile", async () => {
    let finish: (answer: Response) => void = () => undefined;
    const { changes } = store(["one", "two"], {
      answer: () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    });
    const user = userEvent.setup();
    renderApp("/scenarios");
    await user.click(await button("Delete Plan two"));
    const confirm = screen.getByRole("button", { name: "Delete scenario" });
    act(() => {
      confirm.click();
      confirm.click();
    });
    expect(await screen.findByRole("button", { name: "Deleting…" })).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(changes()).toHaveLength(1);
    act(() => {
      finish(new Response(null, { status: 204 }));
    });
    expect(await screen.findByText("“Plan two” was deleted.")).toBeInTheDocument();
    expect(changes()).toHaveLength(1);
  });

  it("does not bring it back from an older list that arrives late", async () => {
    const user = userEvent.setup();
    const all = [saved("one", 1), saved("two", 2)];
    let deleted = false;
    let late = false;
    let arrive: () => void = () => undefined;
    mockApi({
      "/whatif/scenarios": () => {
        const answer = { scenarios: deleted ? all.slice(0, 1) : [...all] };
        if (!late) return answer;
        late = false;
        return new Promise((resolve) => {
          arrive = () => {
            resolve(answer);
          };
        });
      },
      "/whatif/scenarios/one": () => {
        // The rename asks for the list again; that answer is still on its way below.
        late = true;
        return { ...all[0], name: "First" };
      },
      "/whatif/scenarios/two": () => {
        deleted = true;
        return new Response(null, { status: 204 });
      },
    });
    renderApp("/scenarios");
    await user.click(await button("Rename Plan one"));
    await user.keyboard("First{Enter}");
    await screen.findByText(/is now called/);
    await user.click(await button("Delete Plan two"));
    await user.click(screen.getByRole("button", { name: "Delete scenario" }));
    await screen.findByText("“Plan two” was deleted.");
    await act(async () => {
      arrive();
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(screen.queryByRole("button", { name: "Delete Plan two" })).not.toBeInTheDocument();
  });

  it("treats one that is gone already as gone, and keeps the window for other errors", async () => {
    const user = userEvent.setup();
    let failing = true;
    const { lose } = store(["one", "two"], {
      answer: () => (failing ? error(503, "analytic_unavailable", "Try again shortly.") : null),
    });
    renderApp("/scenarios");
    await user.click(await button("Delete Plan two"));
    await user.click(screen.getByRole("button", { name: "Delete scenario" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again shortly.");
    failing = false;
    lose("two");
    await user.click(screen.getByRole("button", { name: "Delete scenario" }));
    expect(await screen.findByText(/“Plan two” no longer exists/)).toBeInTheDocument();
    const back = screen.getByRole("button", { name: "Back to the list" });
    expect(back).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.queryByText("Plan two")).not.toBeInTheDocument();
  });
});

describe("the saved list of the simulator", () => {
  it("renames and deletes there as well", async () => {
    const user = userEvent.setup();
    const { changes } = store(["one", "two"]);
    const { router } = renderApp("/what-if?compare=one,two");
    await user.click(await button("Rename Plan one"));
    await user.keyboard("Kept{Enter}");
    expect(await button("Open Kept")).toBeInTheDocument();
    await user.click(await button("Delete Plan two"));
    await user.click(screen.getByRole("button", { name: "Delete scenario" }));
    expect(await screen.findByText("“Plan two” was deleted.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open Plan two" })).not.toBeInTheDocument();
    expect(changes().map((c) => c.init?.method)).toEqual(["PATCH", "DELETE"]);
    // The link to the comparison carries the parameter on.
    await waitFor(() => {
      expect(compared(router)).toBe("one");
    });
  });
});
