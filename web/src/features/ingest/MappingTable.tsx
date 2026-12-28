/** One row per field of the metric model, with the column of the file that fills it. */
import { TriangleAlert } from "lucide-react";
import type { IngestTarget } from "@/api/types";
import { Badge } from "@/components/Badge";
import { Select, type SelectOption } from "@/components/Select";
import { count } from "@/lib/format";
import { cn } from "@/lib/utils";
import { type Draft, groupField, type Problem, sampleOf, sections, TYPE_WORDS } from "./mapping";

interface MappingTableProps {
  draft: Draft;
  problems: Problem[];
  /** Targets the server has named in its refusal. */
  refused: string[];
  /** The element id of the control of a field. */
  idOf: (field: string) => string;
  onChange: (mapping: Record<string, string>) => void;
}

export function FieldProblem({ id, texts }: { id: string; texts: string[] }) {
  if (texts.length === 0) return null;
  return (
    <p id={id} className="mt-1 flex gap-1.5 text-xs font-normal text-negative">
      <TriangleAlert aria-hidden className="mt-px size-3.5 shrink-0" />
      <span className="min-w-0 wrap-anywhere">{texts.join(" ")}</span>
    </p>
  );
}

/** What the chosen column looks like, to recognize a wrong one at a glance. */
function ColumnFacts({ draft, name }: { draft: Draft; name: string }) {
  const column = draft.upload.columns.find((c) => c.name === name);
  if (!column) return null;
  const { max_segment_values: cap } = draft.upload.limits;
  const sample = sampleOf(draft.upload, name);
  const facts = [
    TYPE_WORDS[column.type],
    column.distinct > cap ? `more than ${count(cap, "value")}` : count(column.distinct, "value"),
    ...(column.empty > 0 ? [count(column.empty, "empty cell")] : []),
    ...(sample === null ? [] : [`e.g. ${sample}`]),
  ];
  return <p className="mt-1 text-xs wrap-anywhere text-ink-muted">{facts.join(" · ")}</p>;
}

export function MappingTable({ draft, problems, refused, idOf, onChange }: MappingTableProps) {
  const { upload, mapping } = draft;
  const textsOf = (field: string) => problems.filter((p) => p.field === field).map((p) => p.text);
  const options: SelectOption[] = [
    { value: "", label: "Not mapped" },
    ...upload.columns.map((c) => ({ value: c.name, label: c.name, hint: TYPE_WORDS[c.type] })),
  ];
  const set = (target: string, column: string) => {
    const rest = Object.entries(mapping).filter(([id]) => id !== target);
    onChange(Object.fromEntries(column === "" ? rest : [...rest, [target, column]]));
  };

  const row = (target: IngestTarget, group: string | null) => {
    const id = idOf(target.id);
    const texts = textsOf(target.id);
    const groupWrong = group !== null && textsOf(groupField(group)).length > 0;
    const described = [
      `${id}-about`,
      ...(texts.length > 0 ? [`${id}-problem`] : []),
      ...(group !== null && groupWrong ? [`${idOf(groupField(group))}-problem`] : []),
    ];
    const chosen = mapping[target.id] ?? "";
    return (
      <tr key={target.id}>
        <th
          scope="row"
          className={cn(
            "border-t border-line px-3 py-2.5 text-left align-top font-normal",
            group !== null && "border-l-2 border-l-accent",
          )}
        >
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-medium">{target.label}</span>
            {group === null && (
              <Badge tone={target.required ? "accent" : "neutral"}>
                {target.required ? "Required" : "Optional"}
              </Badge>
            )}
          </span>
          <span id={`${id}-about`} className="mt-0.5 block text-xs text-ink-muted">
            {target.description}
          </span>
        </th>
        <td className="border-t border-line py-2.5 pr-3 align-top">
          <Select
            id={id}
            variant="field"
            label={target.label}
            value={chosen}
            options={options}
            required={target.required}
            invalid={texts.length > 0 || groupWrong || refused.includes(target.id)}
            describedBy={described.join(" ")}
            onChange={(column) => {
              set(target.id, column);
            }}
          />
          <ColumnFacts draft={draft} name={chosen} />
          <FieldProblem id={`${id}-problem`} texts={texts} />
        </td>
      </tr>
    );
  };

  return (
    <div className="rounded border border-line">
      <table className="w-full table-fixed text-sm">
        <caption className="sr-only">Fields and the columns that fill them</caption>
        <thead>
          <tr className="bg-sunken text-left text-xs text-ink-muted">
            <th scope="col" className="w-[45%] rounded-tl px-3 py-2 font-semibold sm:w-1/2">
              Field
            </th>
            <th scope="col" className="rounded-tr py-2 pr-3 font-semibold">
              Column in your file
            </th>
          </tr>
        </thead>
        {sections(upload.targets).map(({ group, items }) => (
          <tbody key={items[0]?.id}>
            {group !== null && (
              <tr>
                <th
                  scope="rowgroup"
                  colSpan={2}
                  className="border-t border-l-2 border-line border-l-accent bg-accent-tint px-3 py-2 text-left font-medium"
                >
                  Map exactly one of these {items.length} fields
                  <FieldProblem
                    id={`${idOf(groupField(group))}-problem`}
                    texts={textsOf(groupField(group))}
                  />
                </th>
              </tr>
            )}
            {items.map((target) => row(target, group))}
          </tbody>
        ))}
      </table>
    </div>
  );
}
