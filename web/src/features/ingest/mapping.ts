/** What the wizard knows about the mapping of columns to targets, and what is wrong with it. */
import type { IngestColumn, IngestRunRequest, IngestTarget, IngestUpload } from "@/api/types";

/** `IngestRunRequest.workspace_name` of the API; a test compares it with docs/openapi.json. */
export const NAME_MAX = 60;

/** Everything a person has chosen for one uploaded file. */
export interface Draft {
  upload: IngestUpload;
  /** Target id to column name; a target without a column is absent. */
  mapping: Record<string, string>;
  /** Empty until it is chosen; needed only when the column fits several formats. */
  dateFormat: string;
  /** Empty until it is chosen; needed only when the file does not say which one it uses. */
  decimal: string;
  currency: string;
  name: string;
}

export const draftOf = (upload: IngestUpload): Draft => ({
  upload,
  mapping: upload.suggested_mapping,
  dateFormat: "",
  decimal: "",
  currency: upload.default_currency,
  name: upload.suggested_name.slice(0, NAME_MAX),
});

/** Names of the column types in words. */
export const TYPE_WORDS: Record<IngestColumn["type"], string> = {
  integer: "whole number",
  number: "number",
  date: "date",
  boolean: "yes/no",
  text: "text",
};

/** `a, b or c`. */
export const orList = (words: string[]): string =>
  words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} or ${words.at(-1) ?? ""}`;

export const DATE_FORMAT = "date_format";
export const DECIMAL = "decimal_separator";
export const WORKSPACE_NAME = "workspace_name";
export const groupField = (group: string): string => `one_of:${group}`;

/** Targets in the order of the API; the ones of a `one_of` group stand together. */
export function sections(
  targets: IngestTarget[],
): { group: string | null; items: IngestTarget[] }[] {
  const out: { group: string | null; items: IngestTarget[] }[] = [];
  for (const target of targets) {
    const group = target.one_of;
    const last = out.at(-1);
    const same = group === null ? last : out.find((s) => s.group === group);
    if (same?.group === group) same.items.push(target);
    else out.push({ group, items: [target] });
  }
  return out;
}

const columnOf = ({ upload, mapping }: Draft, target: IngestTarget): IngestColumn | undefined =>
  upload.columns.find((c) => c.name === mapping[target.id]);

/** The mapped column of dates, with the formats that all of its values fit. */
export function dateColumn(draft: Draft): { column: IngestColumn; formats: string[] } | null {
  const target = draft.upload.targets.find((t) => t.accepts.includes("date"));
  const column = target && columnOf(draft, target);
  return column?.type === "date" ? { column, formats: column.date_formats } : null;
}

export interface Problem {
  /** A target id, a group, `DATE_FORMAT`, `DECIMAL` or `WORKSPACE_NAME`. */
  field: string;
  /** Name of the field, for the list next to the button. */
  label: string;
  text: string;
}

function targetProblems(draft: Draft, target: IngestTarget): string[] {
  const name = draft.mapping[target.id];
  if (name === undefined) return target.required ? ["Choose a column."] : [];
  const out: string[] = [];
  const column = columnOf(draft, target);
  if (column && !target.accepts.includes(column.type)) {
    const wanted = orList(target.accepts.map((t) => TYPE_WORDS[t]));
    out.push(`“${name}” holds: ${TYPE_WORDS[column.type]}. This field needs: ${wanted}.`);
  }
  const others = draft.upload.targets.filter(
    (t) => t.id !== target.id && draft.mapping[t.id] === name,
  );
  if (others.length > 0) {
    const labels = others.map((t) => t.label).join(", ");
    out.push(`“${name}” is also used for ${labels}. A column can serve one field only.`);
  }
  return out;
}

/** Why the pipeline cannot start yet, in the order of the form. */
export function problemsOf(draft: Draft): Problem[] {
  const out: Problem[] = [];
  for (const { group, items } of sections(draft.upload.targets)) {
    if (group !== null) {
      const chosen = items.filter((t) => draft.mapping[t.id] !== undefined);
      const labels = orList(items.map((t) => t.label));
      if (chosen.length !== 1) {
        const text =
          chosen.length === 0 ? "Choose a column for one of them." : "Keep one and unmap the rest.";
        out.push({ field: groupField(group), label: labels, text });
      }
    }
    for (const target of items) {
      for (const text of targetProblems(draft, target)) {
        out.push({ field: target.id, label: target.label, text });
      }
    }
  }
  const dates = dateColumn(draft);
  if (dates && dates.formats.length > 1 && !dates.formats.includes(draft.dateFormat)) {
    const text = `The dates in “${dates.column.name}” fit several formats. Choose the right one.`;
    out.push({ field: DATE_FORMAT, label: "Date format", text });
  }
  const decimals = draft.upload.decimal_separators;
  if (decimals.length > 1 && !decimals.some((d) => d.id === draft.decimal)) {
    const text = "The numbers fit both a decimal point and a decimal comma. Choose the right one.";
    out.push({ field: DECIMAL, label: "Decimal separator", text });
  }
  if (draft.name.trim() === "") {
    out.push({ field: WORKSPACE_NAME, label: "Workspace name", text: "Enter a name." });
  }
  return out;
}

export function requestOf(draft: Draft): IngestRunRequest {
  const formats = dateColumn(draft)?.formats ?? [];
  const format = formats.length > 1 ? draft.dateFormat : formats[0];
  return {
    upload_id: draft.upload.upload_id,
    workspace_name: draft.name.trim(),
    column_mapping: draft.mapping,
    currency: draft.currency,
    ...(format ? { date_format: format } : {}),
    ...(draft.decimal === "." || draft.decimal === "," ? { decimal_separator: draft.decimal } : {}),
  };
}

/** The first value of a column in the preview, to recognize it by. */
export function sampleOf({ columns, preview }: IngestUpload, name: string): string | null {
  const i = columns.findIndex((c) => c.name === name);
  return preview.map((row) => row[i] ?? null).find((cell) => cell !== null && cell !== "") ?? null;
}
