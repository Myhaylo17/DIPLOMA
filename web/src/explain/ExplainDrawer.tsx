import { Check, Copy, X } from "lucide-react";
import { Dialog } from "radix-ui";
import { type ReactNode, useCallback, useContext, useMemo, useRef, useState } from "react";
import { useExplainQuery } from "@/api/queries";
import type { ExplainResponse } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Hint } from "@/components/Hint";
import { QueryState } from "@/components/QueryState";
import { Button } from "@/components/ui/button";
import { byUnit, EMPTY, number, scientific } from "@/lib/format";
import { AppContext } from "@/state/appContext";
import { ExplainContext } from "./context";

function shown(value: number | string | null, unit: string | null): string {
  if (value === null) return EMPTY;
  if (typeof value === "string") return value;
  if (value !== 0 && Math.abs(value) < 1e-6) return scientific(value);
  // Two digits, as the most exact page shows a share, so that both can be compared.
  return byUnit(value, unit, unit === "share" || unit === "points" ? { digits: 2 } : {});
}

/** Inputs carry no unit in the API, so small ratios keep enough digits to be checked by hand. */
function inputValue(value: number | string | null): string {
  if (typeof value !== "number") return value ?? EMPTY;
  if (value !== 0 && Math.abs(value) < 1e-6) return scientific(value);
  return number(value, { digits: Number.isInteger(value) ? 0 : Math.abs(value) < 10 ? 6 : 2 });
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-line px-5 py-4">
      <h3 className="mb-2 text-xs font-semibold text-ink-muted">{title}</h3>
      {children}
    </section>
  );
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      variant="ghost"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => {
            setDone(false);
          }, 1500);
        });
      }}
    >
      {done ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
      {done ? "Copied" : "Copy"}
    </Button>
  );
}

function Explanation({ data, seen }: { data: ExplainResponse; seen: string | undefined }) {
  const layers = useMemo(() => {
    const groups = new Map<string, ExplainResponse["lineage"]>();
    for (const step of data.lineage) {
      groups.set(step.layer, [...(groups.get(step.layer) ?? []), step]);
    }
    return [...groups];
  }, [data.lineage]);

  return (
    <>
      <div className="px-5 pb-4">
        <p className="font-display text-2xl leading-tight font-semibold break-words">
          {shown(data.value, data.unit)}
        </p>
        {seen !== undefined && seen !== data.data_version && (
          <p
            role="status"
            className="mt-2 rounded border border-warning/40 bg-warning-tint px-3 py-2 text-sm text-warning"
          >
            New data were published after this page was opened. This is the number in the new data;
            the page behind is being updated to it.
          </p>
        )}
      </div>
      <Section title="Formula">
        <p className="font-mono text-xs leading-relaxed break-words">{data.formula}</p>
      </Section>
      {data.inputs.length > 0 && (
        <Section title="Substituted values">
          <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1">
            {data.inputs.map((input, i) => (
              <div key={`${input.label}-${i}`} className="contents">
                <dt className="text-ink-muted">{input.label}</dt>
                <dd className="text-right font-medium break-all">{inputValue(input.value)}</dd>
              </div>
            ))}
          </dl>
        </Section>
      )}
      {data.notes.length > 0 && (
        <Section title="How far to trust it">
          <ul className="list-disc space-y-1 pl-4">
            {data.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </Section>
      )}
      {data.queries.length > 0 && (
        <Section title="Generated SQL">
          <div className="space-y-3">
            {data.queries.map((q) => (
              <details
                key={q.name}
                open={data.queries.length === 1}
                className="rounded border border-line"
              >
                <summary className="px-3 py-2 font-mono text-xs">{q.name}</summary>
                <div className="border-t border-line bg-sunken p-3">
                  <pre
                    tabIndex={0}
                    aria-label={`SQL of ${q.name}`}
                    className="max-h-64 overflow-auto font-mono text-xs leading-relaxed whitespace-pre-wrap"
                  >
                    {q.sql}
                  </pre>
                  {Object.keys(q.parameters).length > 0 && (
                    <p className="mt-2 font-mono text-xs break-words text-ink-muted">
                      {Object.entries(q.parameters)
                        .map(([k, v]) => `$${k} = ${JSON.stringify(v)}`)
                        .join("  ")}
                    </p>
                  )}
                  <CopyButton text={q.sql} label={`Copy SQL of ${q.name}`} />
                </div>
              </details>
            ))}
          </div>
        </Section>
      )}
      {layers.length > 0 && (
        <Section title="Lineage">
          <ol className="space-y-2 border-l-2 border-line pl-4">
            {layers.map(([layer, steps]) => (
              <li key={layer}>
                <p className="text-xs font-semibold capitalize">{layer.replaceAll("_", " ")}</p>
                <ul className="mt-1 flex flex-wrap gap-1">
                  {steps.map((s) => (
                    <li key={s.id}>
                      <Hint content={s.description} info>
                        <button type="button" className="cursor-help rounded-sm">
                          <Badge className="font-mono font-normal">{s.label}</Badge>
                        </button>
                      </Hint>
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
        </Section>
      )}
      <Section title="Key">
        <p className="font-mono text-xs break-all text-ink-muted">{data.key}</p>
        <p className="mt-1 text-xs text-ink-muted">Data version {data.data_version}</p>
      </Section>
    </>
  );
}

/** Provides `useExplain()` and renders the "Explain this number" drawer. */
export function ExplainProvider({ children }: { children: ReactNode }) {
  const [key, setKey] = useState<string | null>(null);
  /** Version of the data on the page at the moment of the click. */
  const [seen, setSeen] = useState<string>();
  const version = useContext(AppContext)?.meta.data_version;
  const query = useExplainQuery(key);
  /** The dialog has no trigger element of its own, so the opener is remembered by hand. */
  const opener = useRef<Element | null>(null);
  const open = useCallback(
    (next: string) => {
      opener.current = document.activeElement;
      setKey(next);
      setSeen(version);
    },
    [version],
  );

  return (
    <ExplainContext value={open}>
      {children}
      <Dialog.Root
        open={key !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) setKey(null);
        }}
      >
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/25" data-print="hide" />
          <Dialog.Content
            aria-describedby={undefined}
            data-testid="explain-drawer"
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              if (opener.current instanceof HTMLElement) opener.current.focus();
            }}
            className="fixed inset-y-0 right-0 z-50 w-[min(480px,100vw)] overflow-y-auto border-l border-line bg-surface shadow-2xl outline-none"
          >
            <div className="sticky top-0 z-10 flex items-start justify-between gap-3 bg-surface px-5 pt-4 pb-2">
              <div>
                <p className="text-xs text-ink-muted">Explain this number</p>
                <Dialog.Title className="font-display text-lg leading-snug font-semibold">
                  {query.data?.title ?? (query.isError ? "No explanation" : "Loading")}
                </Dialog.Title>
              </div>
              <Dialog.Close asChild>
                <Button variant="ghost" size="icon" aria-label="Close">
                  <X aria-hidden className="size-5" />
                </Button>
              </Dialog.Close>
            </div>
            <QueryState query={query}>
              {(data) => <Explanation data={data} seen={seen} />}
            </QueryState>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </ExplainContext>
  );
}
