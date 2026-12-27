import { Save } from "lucide-react";
import { type SubmitEvent, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useSaveScenario, useScenariosQuery } from "@/api/queries";
import type { Scenario, SimulateRequest } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Modal } from "@/components/Modal";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Button } from "@/components/ui/button";
import { NameField } from "@/features/scenarios/NameField";
import { ScenarioActions, ScenarioManager } from "@/features/scenarios/ScenarioManager";
import { timestamp } from "@/lib/format";
import { PAGES } from "@/shell/pages";
import { useApp } from "@/state/appContext";
import { encodeFilters, encodeLevers } from "@/state/urlState";
import { describeLevers } from "./LeverPanel";

interface SaveScenarioProps {
  request: SimulateRequest;
  disabled: boolean;
  /** The answer on screen is not yet the one of these levers. */
  updating: boolean;
}

export function SaveScenario({ request, disabled, updating }: SaveScenarioProps) {
  const { url } = useApp();
  const save = useSaveScenario(url.profile);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  // A second Enter before the first is drawn would save the name twice and be refused (409).
  const running = useRef(false);
  const blocked = disabled || updating;

  const change = (next: boolean) => {
    setOpen(next);
    if (next) {
      save.reset();
      setName("");
      running.current = false;
    }
  };
  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (running.current || blocked || name.trim() === "") return;
    running.current = true;
    save.mutate(
      { ...request, name: name.trim() },
      {
        onSuccess: () => {
          // The lock stays until the window is opened again: it is still on screen for a moment.
          setOpen(false);
        },
        onError: () => {
          running.current = false;
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onOpenChange={change}
      title="Save scenario"
      hint="Stores the levers, the filters and the result on this data version."
      trigger={
        <Button variant="default" disabled={blocked}>
          <Save aria-hidden className="size-4" /> Save Scenario As...
        </Button>
      }
    >
      <form onSubmit={submit} className="mt-4 space-y-3">
        <NameField value={name} onChange={setName} error={save.error?.message ?? null} />
        <div className="flex justify-end">
          <Button
            type="submit"
            variant="default"
            size="default"
            disabled={name.trim() === "" || save.isPending || blocked}
          >
            {save.isPending ? "Saving…" : "Save scenario"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export function SavedScenarios() {
  const { meta, url } = useApp();
  const { search } = useLocation();
  const query = useScenariosQuery(url.profile);
  const open = (s: Scenario) => {
    url.patch({
      levers: encodeLevers(s.levers),
      filters: encodeFilters(s.filters),
      elasticity: s.use_elasticity ? undefined : "0",
    });
  };
  return (
    <Panel
      title="Saved scenarios"
      hint="Opening one sets its levers and filters and recalculates."
      actions={
        <Link
          to={{ pathname: PAGES.compare.path, search }}
          className="rounded-xs text-sm font-medium text-accent hover:underline"
        >
          Compare side by side
        </Link>
      }
    >
      <ScenarioManager>
        <QueryState
          query={query}
          height={80}
          empty={(d) =>
            d.scenarios.length === 0 && (
              <EmptyState title="No saved scenarios">
                Move a lever, then use “Save Scenario As...”.
              </EmptyState>
            )
          }
        >
          {(d) => (
            <ul className="divide-y divide-line">
              {d.scenarios.map((s) => (
                <li key={s.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2">
                  <div className="min-w-0 flex-1 basis-48">
                    <p className="font-medium wrap-anywhere">
                      {s.name} {s.stale && <Badge tone="warning">Saved on older data</Badge>}
                    </p>
                    <p className="text-xs text-ink-muted">
                      {describeLevers(meta, s.levers)} · {timestamp(s.created_at)}
                    </p>
                  </div>
                  <Button
                    aria-label={`Open ${s.name}`}
                    onClick={() => {
                      open(s);
                    }}
                  >
                    Open
                  </Button>
                  <ScenarioActions scenario={s} />
                </li>
              ))}
            </ul>
          )}
        </QueryState>
      </ScenarioManager>
    </Panel>
  );
}
