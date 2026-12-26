import { Pencil, Trash2 } from "lucide-react";
import {
  createContext,
  type ReactNode,
  type SubmitEvent,
  use,
  useCallback,
  useMemo,
  useRef,
  useState,
} from "react";
import { isUnknownScenario } from "@/api/client";
import { useDeleteScenario, useRenameScenario } from "@/api/queries";
import type { Scenario } from "@/api/types";
import { Hint } from "@/components/Hint";
import { Modal } from "@/components/Modal";
import { Button } from "@/components/ui/button";
import { useApp } from "@/state/appContext";
import { NameField } from "./NameField";

type Kind = "rename" | "delete";
type Start = (kind: Kind, scenario: Scenario, trigger: HTMLElement) => void;

const ManagerContext = createContext<Start | null>(null);

interface FormProps {
  scenario: Scenario;
  onCancel: () => void;
  onDone: (message: string) => void;
  /** Tells the window that a request runs: it must not close over an answer it has to show. */
  onBusy: (busy: boolean) => void;
  onGone: () => void;
}

/** Somebody else deleted the scenario first: nothing is left to do but to say so. */
function Gone({ name, onClose }: { name: string; onClose: () => void }) {
  return (
    <div className="mt-4 space-y-3">
      <p role="alert" className="text-sm wrap-anywhere">
        “{name}” no longer exists: it was already deleted elsewhere. The list is up to date again.
      </p>
      <div className="flex justify-end">
        <Button autoFocus size="default" onClick={onClose}>
          Back to the list
        </Button>
      </div>
    </div>
  );
}

function RenameForm({ scenario, onCancel, onDone, onBusy, onGone }: FormProps) {
  const { url } = useApp();
  const rename = useRenameScenario(url.profile);
  const [name, setName] = useState(scenario.name);
  const field = useRef<HTMLInputElement>(null);
  // A second Enter before the first is drawn must not send a second request.
  const running = useRef(false);

  if (isUnknownScenario(rename.error)) return <Gone name={scenario.name} onClose={onCancel} />;

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    const next = name.trim();
    if (running.current || next === "") return;
    if (next === scenario.name) {
      onCancel();
      return;
    }
    running.current = true;
    onBusy(true);
    rename.mutate(
      { id: scenario.id, name: next },
      {
        onSuccess: (saved) => {
          onDone(`“${scenario.name}” is now called “${saved.name}”.`);
        },
        onError: (error) => {
          if (isUnknownScenario(error)) onGone();
          else field.current?.focus();
        },
        onSettled: () => {
          running.current = false;
          onBusy(false);
        },
      },
    );
  };
  return (
    <form onSubmit={submit} className="mt-4 space-y-3">
      <NameField
        ref={field}
        value={name}
        error={rename.error?.message ?? null}
        onChange={(next) => {
          setName(next);
          if (rename.isError) rename.reset();
        }}
      />
      <div className="flex justify-end gap-2">
        <Button size="default" onClick={onCancel} disabled={rename.isPending}>
          Cancel
        </Button>
        <Button
          type="submit"
          variant="default"
          size="default"
          disabled={name.trim() === "" || rename.isPending}
        >
          {rename.isPending ? "Renaming…" : "Rename"}
        </Button>
      </div>
    </form>
  );
}

function DeleteForm({ scenario, onCancel, onDone, onBusy, onGone }: FormProps) {
  const { url } = useApp();
  const remove = useDeleteScenario(url.profile);
  const running = useRef(false);

  if (isUnknownScenario(remove.error)) return <Gone name={scenario.name} onClose={onCancel} />;

  const click = () => {
    if (running.current) return;
    running.current = true;
    onBusy(true);
    remove.mutate(scenario.id, {
      onSuccess: () => {
        onDone(`“${scenario.name}” was deleted.`);
      },
      onError: (error) => {
        if (isUnknownScenario(error)) onGone();
      },
      onSettled: () => {
        running.current = false;
        onBusy(false);
      },
    });
  };
  return (
    <div className="mt-4 space-y-3">
      {remove.isError && (
        <p role="alert" className="text-sm text-negative">
          {remove.error.message}
        </p>
      )}
      <div className="flex justify-end gap-2">
        {/* The safe answer has the focus: a stray Enter deletes nothing. */}
        <Button autoFocus size="default" onClick={onCancel} disabled={remove.isPending}>
          Cancel
        </Button>
        <Button variant="danger" size="default" onClick={click} disabled={remove.isPending}>
          {remove.isPending ? "Deleting…" : "Delete scenario"}
        </Button>
      </div>
    </div>
  );
}

/**
 * Renaming and deleting for every list of saved scenarios inside it. The window, the announcement
 * and the place where the focus lands live here and not in a row, because the row disappears.
 */
export function ScenarioManager({ children }: { children: ReactNode }) {
  const { url } = useApp();
  const [action, setAction] = useState<{ kind: Kind; scenario: Scenario } | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const home = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLElement | null>(null);

  const start = useCallback<Start>((kind, scenario, trigger) => {
    back.current = trigger;
    setBusy(false);
    setMessage("");
    setAction({ kind, scenario });
  }, []);

  /** A deleted scenario also leaves the comparison that the link names. */
  const leave = (id: string) => {
    const ids = url.get("compare")?.split(",") ?? [];
    if (!ids.includes(id)) return;
    url.patch({ compare: ids.filter((other) => other !== id).join(",") }, { replace: true });
  };

  const scenario = action?.scenario;
  const renaming = action?.kind === "rename";
  const cancel = () => {
    setAction(null);
  };
  const form = scenario && {
    scenario,
    onCancel: cancel,
    onBusy: setBusy,
    onGone: () => {
      leave(scenario.id);
    },
  };
  return (
    <ManagerContext value={start}>
      <div
        ref={home}
        role="group"
        aria-label="Saved scenarios"
        tabIndex={-1}
        className="rounded-card outline-offset-4"
      >
        <p role="status" className={message ? "mb-3 text-sm wrap-anywhere" : undefined}>
          {message}
        </p>
        {children}
      </div>
      {form && (
        <Modal
          open
          alert={!renaming}
          title={renaming ? "Rename scenario" : "Delete scenario?"}
          hint={
            renaming ? (
              "Only the name changes. The levers and the stored result stay."
            ) : (
              <span className="text-sm wrap-anywhere text-ink">
                “{form.scenario.name}” will be deleted together with its stored result. This cannot
                be undone.
              </span>
            )
          }
          onOpenChange={(open) => {
            if (!open && !busy) cancel();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            // The row of a deleted scenario is gone, and its button with it.
            const target = back.current?.isConnected ? back.current : home.current;
            target?.focus({ preventScroll: true });
          }}
        >
          {renaming ? (
            <RenameForm
              {...form}
              onDone={(text) => {
                setMessage(text);
                cancel();
              }}
            />
          ) : (
            <DeleteForm
              {...form}
              onDone={(text) => {
                leave(form.scenario.id);
                back.current = null;
                setMessage(text);
                cancel();
              }}
            />
          )}
        </Modal>
      )}
    </ManagerContext>
  );
}

/** The two buttons of one saved scenario; they work inside a `ScenarioManager`. */
export function ScenarioActions({ scenario }: { scenario: Scenario }) {
  const start = use(ManagerContext);
  const actions = useMemo(
    () =>
      [
        { kind: "rename", label: "Rename", icon: Pencil },
        { kind: "delete", label: "Delete", icon: Trash2 },
      ] as const,
    [],
  );
  if (!start) return null;
  return (
    <span className="inline-flex shrink-0" data-print="hide">
      {actions.map(({ kind, label, icon: Icon }) => (
        <Hint key={kind} content={label}>
          <Button
            variant="ghost"
            size="icon"
            aria-label={`${label} ${scenario.name}`}
            onClick={(event) => {
              start(kind, scenario, event.currentTarget);
            }}
          >
            <Icon aria-hidden className="size-4" />
          </Button>
        </Hint>
      ))}
    </span>
  );
}
