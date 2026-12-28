/** The first rows of the file as the server read them, with the fields the columns are mapped to. */
import { Badge } from "@/components/Badge";
import { count, EMPTY } from "@/lib/format";
import { cn } from "@/lib/utils";
import { type Draft, TYPE_WORDS } from "./mapping";

export function PreviewTable({ draft: { upload, mapping } }: { draft: Draft }) {
  const rows = upload.preview.slice(0, 5);
  const name = `First ${count(rows.length, "row")} of the file`;
  const usedBy = (column: string) => upload.targets.filter((t) => mapping[t.id] === column);
  const numeric = upload.columns.map((c) => c.type === "integer" || c.type === "number");
  return (
    <div>
      <h4 className="mb-1.5 text-sm font-medium">{name}</h4>
      <div
        role="region"
        aria-label={name}
        // Scrolls sideways on its own, so it needs a focus stop.
        tabIndex={0}
        // `relative` holds the texts for screen readers inside, or they would widen the window.
        className="relative overflow-x-auto rounded border border-line"
      >
        <table className="w-full border-separate border-spacing-0 text-sm tabular-nums">
          <caption className="sr-only">{name}</caption>
          <thead>
            <tr>
              {upload.columns.map((column, i) => {
                const targets = usedBy(column.name);
                return (
                  <th
                    key={column.name}
                    scope="col"
                    className={cn(
                      "border-b border-line px-3 py-2 align-top text-xs font-semibold whitespace-nowrap",
                      numeric[i] ? "text-right" : "text-left",
                      targets.length > 0 ? "bg-accent-tint" : "bg-sunken text-ink-muted",
                    )}
                  >
                    {column.name}
                    <span className="mt-0.5 block font-normal text-ink-muted">
                      {TYPE_WORDS[column.type]}
                    </span>
                    {targets.map((t) => (
                      <Badge key={t.id} tone="accent" className="mt-1 mr-1 bg-surface last:mr-0">
                        <span className="sr-only">Used for</span>
                        <span aria-hidden>→</span> {t.label}
                      </Badge>
                    ))}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.map((cells, r) => (
              // The rows have no identity of their own and never change places.
              <tr key={r}>
                {upload.columns.map((column, i) => {
                  const cell = cells[i] ?? "";
                  return (
                    <td
                      key={column.name}
                      title={cell.length > 40 ? cell : undefined}
                      className={cn(
                        "max-w-64 truncate px-3 py-1.5",
                        r < rows.length - 1 && "border-b border-line",
                        numeric[i] && "text-right",
                        usedBy(column.name).length > 0 && "bg-accent-tint/50",
                      )}
                    >
                      {cell === "" ? <span className="text-ink-muted">{EMPTY}</span> : cell}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
