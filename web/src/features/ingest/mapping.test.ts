import openapi from "../../../../docs/openapi.json";
import { upload } from "@/test/ingest";
import {
  DATE_FORMAT,
  DECIMAL,
  type Draft,
  draftOf,
  groupField,
  NAME_MAX as LIMIT,
  problemsOf,
  requestOf,
  sampleOf,
  sections,
  WORKSPACE_NAME,
} from "./mapping";

const draft = (change: Partial<Draft> = {}): Draft => ({ ...draftOf(upload), ...change });
const fields = (d: Draft) => problemsOf(d).map((p) => p.field);
const VALUE = groupField("value");

describe("the mapping of an upload", () => {
  it("takes the limit of the name from the contract", () => {
    const { workspace_name } = openapi.components.schemas.IngestRunRequest.properties;
    expect(LIMIT).toBe(workspace_name.maxLength);
  });

  it("starts from the suggestion and has nothing to complain about", () => {
    expect(problemsOf(draft())).toEqual([]);
    expect(requestOf(draft())).toEqual({
      upload_id: upload.upload_id,
      workspace_name: "orders",
      column_mapping: upload.suggested_mapping,
      currency: "UAH",
      date_format: "dmy_dot",
    });
  });

  it("asks for a required column", () => {
    expect(problemsOf(draft({ mapping: { amount: "total", date: "day" } }))).toEqual([
      { field: "segment_1", label: "Segment", text: "Choose a column." },
    ]);
  });

  it("wants exactly one of a group", () => {
    const { amount, ...none } = upload.suggested_mapping;
    expect(fields(draft({ mapping: none }))).toEqual([VALUE]);
    const both = { ...none, amount, unit_price: "each" };
    expect(fields(draft({ mapping: both }))).toEqual([VALUE]);
    expect(fields(draft({ mapping: { ...none, unit_price: "each" } }))).toEqual([]);
  });

  it("marks both fields that share a column", () => {
    const mapping = { ...upload.suggested_mapping, segment_2: "team" };
    const found = problemsOf(draft({ mapping }));
    expect(found.map((p) => p.field)).toEqual(["segment_1", "segment_2"]);
    expect(found[0]?.text).toContain("also used for Second segment");
  });

  it("explains a column of the wrong type", () => {
    const mapping = { ...upload.suggested_mapping, quantity: "each" };
    const [problem] = problemsOf(draft({ mapping }));
    expect(problem).toMatchObject({
      field: "quantity",
      text: "“each” holds: number. This field needs: whole number.",
    });
  });

  it("never guesses a date format", () => {
    const mapping = { ...upload.suggested_mapping, date: "sent" };
    expect(fields(draft({ mapping }))).toEqual([DATE_FORMAT]);
    expect(fields(draft({ mapping, dateFormat: "ymd" }))).toEqual([DATE_FORMAT]);
    const chosen = draft({ mapping, dateFormat: "mdy_slash" });
    expect(fields(chosen)).toEqual([]);
    expect(requestOf(chosen).date_format).toBe("mdy_slash");
  });

  it("never guesses a decimal separator", () => {
    const decimal_separators = [
      { id: ".", label: "Point" },
      { id: ",", label: "Comma" },
    ];
    const open = draft({ upload: { ...upload, decimal_separators } });
    expect(fields(open)).toEqual([DECIMAL]);
    const chosen = { ...open, decimal: "," };
    expect(fields(chosen)).toEqual([]);
    expect(requestOf(chosen).decimal_separator).toBe(",");
    expect(requestOf(draft())).not.toHaveProperty("decimal_separator");
  });

  it("needs a name that is more than spaces", () => {
    expect(fields(draft({ name: "  " }))).toEqual([WORKSPACE_NAME]);
    expect(requestOf(draft({ name: " A " })).workspace_name).toBe("A");
  });

  it("keeps the order of the API and puts a group together", () => {
    const parts = sections(upload.targets);
    expect(parts.map((p) => [p.group, p.items.map((t) => t.id)])).toEqual([
      [null, ["date", "segment_1", "segment_2", "quantity"]],
      ["value", ["amount", "unit_price"]],
      [null, ["status"]],
    ]);
  });

  it("finds a value to recognize a column by", () => {
    expect(sampleOf(upload, "units")).toBe("3");
    expect(sampleOf(upload, "nothing")).toBeNull();
  });
});
