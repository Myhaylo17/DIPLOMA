import { Save, X } from "lucide-react";
import { Dialog } from "radix-ui";
import { type SubmitEvent, useId, useState } from "react";
import { useSaveScenario, useScenariosQuery } from "@/api/queries";
import type { Scenario, SimulateRequest } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Button } from "@/components/ui/button";
import { percent, timestamp } from "@/lib/format";
import { useApp } from "@/state/appContext";
import { encodeFilters, encodeLevers, type Levers } from "@/state/urlState";
import { EVERYTHING } from "./LeverPanel";

interface SaveScenarioProps {
  request: SimulateRequest;
  disabled: boolean;
}

export function SaveScenario({ request, disabled }: SaveScenarioProps) {
  const { url } = useApp();
  const save = useSaveScenario(url.profile);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const id = useId();

  const change = (next: boolean) => {
    setOpen(next);
    if (next) {
      save.reset();
      setName("");
    }
  };
  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    save.mutate(
      { ...request, name: name.trim() },
      {
        onSuccess: () => {
          setOpen(false);
        },
      },
    );
  };

  return (
    <Dialog.Root open={open} onOpenChange={change}>
      <Dialog.Trigger asChild>
        <Button variant="default" disabled={disabled}>
          <Save aria-hidden className="size-4" /> Save Scenario As...
        </Button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/40" />
        <Dialog.Content
          aria-describedby={`${id}-hint`}
          className="fixed top-1/4 left-1/2 z-50 w-[min(26rem,calc(100vw-2rem))] -translate-x-1/2 rounded-card border border-line bg-surface p-5 shadow-xl"
        >
          <div className="flex items-start justify-between">
            <Dialog.Title className="font-display text-base font-semibold">
              Save scenario
            </Dialog.Title>
            <Dialog.Close asChild>
              <Button variant="ghost" size="icon" aria-label="Close">
                <X aria-hidden className="size-4" />
              </Button>
            </Dialog.Close>
          </div>
          <p id={`${id}-hint`} className="mt-1 text-xs text-ink-muted">
            Stores the levers, the filters and the result on this data version.
          </p>
          <form onSubmit={submit} className="mt-4 space-y-3">
            <label htmlFor={id} className="block text-sm font-medium">
              Name
            </label>
            <input
              id={id}
              value={name}
              required
              maxLength={100}
              aria-invalid={save.isError}
              aria-describedby={save.isError ? `${id}-error` : undefined}
              onChange={(e) => {
                setName(e.currentTarget.value);
              }}
              className="h-9 w-full rounded border border-line-strong bg-surface px-2.5 text-sm"
            />
            {save.isError && (
              <p id={`${id}-error`} role="alert" className="text-sm text-negative">
                {save.error.message}
              </p>
            )}
            <div className="flex justify-end">
              <Button
                type="submit"
                variant="default"
                size="default"
                disabled={name.trim() === "" || save.isPending}
              >
                {save.isPending ? "Saving…" : "Save scenario"}
              </Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function describe(levers: Levers, labelOf: (id: string) => string): string {
  const parts = Object.entries(levers).flatMap(([lever, values]) =>
    Object.entries(values).map(([key, v]) =>
      [
        labelOf(lever),
        ...(key === EVERYTHING ? [] : [key]),
        percent(v, { signed: true, digits: 0 }),
      ].join(" "),
    ),
  );
  return parts.length > 0 ? parts.join(", ") : "Baseline";
}

export function SavedScenarios() {
  const { meta, url } = useApp();
  const query = useScenariosQuery(url.profile);
  const labelOf = (id: string) => meta.whatif?.levers.find((l) => l.id === id)?.label ?? id;
  const open = (s: Scenario) => {
    url.patch({
      levers: encodeLevers(s.levers),
      filters: encodeFilters(s.filters),
      elasticity: s.use_elasticity ? undefined : "0",
    });
  };
  return (
    <Panel title="Saved scenarios" hint="Opening one sets its levers and filters and recalculates.">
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
                <div className="min-w-0 flex-1">
                  <p className="font-medium">
                    {s.name}{" "}
                    {s.stale && (
                      <Badge tone="warning" title="The data were refreshed after it was saved">
                        Saved on older data
                      </Badge>
                    )}
                  </p>
                  <p className="text-xs text-ink-muted">
                    {describe(s.levers, labelOf)} · {timestamp(s.created_at)}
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
              </li>
            ))}
          </ul>
        )}
      </QueryState>
    </Panel>
  );
}
