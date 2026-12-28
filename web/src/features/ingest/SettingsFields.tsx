/** What the columns do not say: how dates are written, the currency and the name. */
import type { KeyboardEvent } from "react";
import { Select } from "@/components/Select";
import {
  DATE_FORMAT,
  dateColumn,
  type Draft,
  NAME_MAX,
  type Problem,
  WORKSPACE_NAME,
} from "./mapping";
import { FieldProblem } from "./MappingTable";

interface SettingsFieldsProps {
  draft: Draft;
  problems: Problem[];
  /** What the server says against the name. */
  nameRefusal: string | null;
  idOf: (field: string) => string;
  onEdit: (change: Partial<Draft>) => void;
  onSubmit: () => void;
}

function DateFormat({ draft, problems, idOf, onEdit }: SettingsFieldsProps) {
  const formats = dateColumn(draft)?.formats ?? [];
  if (formats.length === 0) return null;
  const labelOf = (format: string) =>
    draft.upload.date_formats.find((f) => f.id === format)?.label ?? format;
  const id = idOf(DATE_FORMAT);
  const texts = problems.filter((p) => p.field === DATE_FORMAT).map((p) => p.text);
  return (
    <div>
      <p className="mb-1 text-sm font-medium">Date format</p>
      {formats.length === 1 ? (
        <p className="flex min-h-9 items-center">{labelOf(formats[0] ?? "")}</p>
      ) : (
        <>
          <Select
            id={id}
            variant="field"
            label="Date format"
            value={draft.dateFormat}
            options={[
              ...(draft.dateFormat === "" ? [{ value: "", label: "Choose a format" }] : []),
              ...formats.map((f) => ({ value: f, label: labelOf(f) })),
            ]}
            required
            invalid={texts.length > 0}
            describedBy={texts.length > 0 ? `${id}-problem` : undefined}
            onChange={(dateFormat) => {
              onEdit({ dateFormat });
            }}
          />
          <FieldProblem id={`${id}-problem`} texts={texts} />
        </>
      )}
    </div>
  );
}

function NameField({ draft, problems, nameRefusal, idOf, onEdit, onSubmit }: SettingsFieldsProps) {
  const id = idOf(WORKSPACE_NAME);
  const texts =
    nameRefusal === null
      ? problems.filter((p) => p.field === WORKSPACE_NAME).map((p) => p.text)
      : [nameRefusal];
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-medium">
        Workspace name
      </label>
      <input
        id={id}
        value={draft.name}
        required
        maxLength={NAME_MAX}
        autoComplete="off"
        aria-invalid={texts.length > 0}
        aria-describedby={`${id}-limit${texts.length > 0 ? ` ${id}-problem` : ""}`}
        onChange={(event) => {
          onEdit({ name: event.currentTarget.value });
        }}
        onKeyDown={(event: KeyboardEvent) => {
          if (event.key === "Enter") onSubmit();
        }}
        className="h-9 w-full rounded border border-line-strong bg-surface px-2.5 text-sm aria-invalid:border-negative"
      />
      <p id={`${id}-limit`} className="mt-1 text-xs text-ink-muted">
        Up to {NAME_MAX} characters.
      </p>
      <div role={nameRefusal === null ? undefined : "alert"}>
        <FieldProblem id={`${id}-problem`} texts={texts} />
      </div>
    </div>
  );
}

export function SettingsFields(props: SettingsFieldsProps) {
  const { draft, onEdit } = props;
  return (
    <div className="grid items-start gap-4 sm:grid-cols-3">
      <DateFormat {...props} />
      <div>
        <p className="mb-1 text-sm font-medium">Currency</p>
        <Select
          variant="field"
          label="Currency"
          value={draft.currency}
          options={draft.upload.currencies.map((c) => ({ value: c.id, label: c.label }))}
          onChange={(currency) => {
            onEdit({ currency });
          }}
        />
      </div>
      <NameField {...props} />
    </div>
  );
}
