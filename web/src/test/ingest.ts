/** Hand-written answers of the data ingest, checked against the generated types, and its server. */
import { screen } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import type {
  IngestColumn,
  IngestJob,
  IngestTarget,
  IngestUpload,
  MetaSchema,
  User,
  Workspace,
  WorkspaceList,
} from "@/api/types";
import { type Call, fixtures, ingestLimits, mockApi, workspaces } from "./api";
import { renderApp } from "./render";

export const WORKSPACE_ID = "ws_0123456789ab";

const column = (
  name: string,
  type: IngestColumn["type"],
  more: Partial<IngestColumn> = {},
): IngestColumn => ({ name, type, empty: 0, distinct: 4, date_formats: [], ...more });

const target = (
  id: string,
  label: string,
  accepts: IngestTarget["accepts"],
  more: Partial<IngestTarget> = {},
): IngestTarget => ({
  id,
  label,
  description: `About ${label}.`,
  required: false,
  one_of: null,
  accepts,
  ...more,
});

export const upload = {
  upload_id: `up_${"0".repeat(32)}`,
  file_name: "orders.csv",
  format: "csv",
  size_bytes: 2048,
  rows: 1204,
  delimiter: ";",
  decimal_separator: ",",
  decimal_separators: [{ id: ",", label: "Comma" }],
  columns: [
    column("day", "date", { distinct: 51, date_formats: ["dmy_dot"] }),
    column("sent", "date", { distinct: 51, date_formats: ["dmy_slash", "mdy_slash"] }),
    column("team", "text"),
    column("units", "integer", { empty: 2 }),
    column("total", "number"),
    column("each", "number"),
  ],
  preview: [
    ["31.01.2024", "01/02/2024", "North", "3", "30.00", "10.00"],
    ["01.02.2024", "02/02/2024", "South", null, "12.50", "12.50"],
  ],
  targets: [
    target("date", "Date", ["date"], { required: true }),
    target("segment_1", "Segment", ["text", "integer", "boolean"], { required: true }),
    target("segment_2", "Second segment", ["text", "integer", "boolean"]),
    target("quantity", "Quantity", ["integer"]),
    target("amount", "Total amount", ["number", "integer"], { one_of: "value" }),
    target("unit_price", "Price per unit", ["number", "integer"], { one_of: "value" }),
    target("status", "Status", ["text", "boolean", "integer"]),
  ],
  suggested_mapping: { date: "day", segment_1: "team", quantity: "units", amount: "total" },
  date_formats: [
    { id: "dmy_dot", label: "31.01.2024" },
    { id: "dmy_slash", label: "31/01/2024" },
    { id: "mdy_slash", label: "01/31/2024" },
  ],
  currencies: [
    { id: "UAH", label: "UAH" },
    { id: "EUR", label: "EUR" },
  ],
  default_currency: "UAH",
  suggested_name: "orders",
  limits: ingestLimits,
  expires_at: "2026-01-01T01:00:00Z",
} satisfies IngestUpload;

const STAGES = [
  ["raw", "Raw"],
  ["bronze", "Bronze"],
  ["dq_gate", "DQ Gate"],
  ["silver", "Silver"],
  ["gold", "Gold"],
  ["publish", "Publish"],
] as const;

/** A job at a stage; the ones before it are done. */
export function jobAt(
  status: IngestJob["status"],
  stage: IngestJob["stage"],
  more: Partial<IngestJob> = {},
): IngestJob {
  const at = STAGES.findIndex(([id]) => id === stage);
  const current = { queued: "pending", running: "running", succeeded: "done", failed: "failed" };
  return {
    job_id: "job1",
    workspace_id: WORKSPACE_ID,
    workspace_name: "orders",
    status,
    stage,
    stages: STAGES.map(([id, label], i) => ({
      id,
      label,
      status: i < at ? "done" : i > at ? "pending" : (current[status] as "done"),
    })),
    rows_in: null,
    rows_passed: null,
    rows_quarantined: null,
    rows_warned: null,
    quarantined_by_rule: [],
    notes: [],
    error: null,
    created_at: "2026-01-01T00:00:00Z",
    finished_at: null,
    ...more,
  };
}

export const COUNTS = {
  rows_in: 1204,
  rows_passed: 1180,
  rows_quarantined: 24,
  rows_warned: 0,
  quarantined_by_rule: [{ code: "F01", title: "Date is missing", rows: 24 }],
} satisfies Partial<IngestJob>;

export const uploaded: Workspace = {
  id: WORKSPACE_ID,
  name: "orders",
  kind: "upload",
  readonly: false,
  data_label: "Uploaded data",
  run_id: "r1",
  source_file: "orders.csv",
  rows_passed: 1180,
  rows_quarantined: 24,
  created_at: "2026-01-01T00:00:00Z",
};

/** The schema of the uploaded workspace: the recorded one under another name. */
export const uploadedMeta: MetaSchema = {
  ...fixtures.meta,
  profile: { id: WORKSPACE_ID, label: "orders", data_label: "Uploaded data" },
};

export const refuse = (
  status: number,
  code: string,
  message: string,
  details: Record<string, unknown> | null = null,
) => new Response(JSON.stringify({ code, message, trace_id: "t1", details }), { status });

export const person = (name: string, more: Partial<User> = {}): User => ({
  id: `user-${name}`,
  email: `${name}@example.com`,
  email_verified: true,
  display_name: null,
  avatar_url: null,
  ...more,
});
export const ann = person("ann");

interface ServerOptions {
  /** Who is signed in; the uploads are hers. */
  user?: User | null;
  /** Answers of the job route, one per question; the last one stays. */
  jobs?: (IngestJob | (() => unknown))[];
  uploads?: Workspace[];
  overrides?: Parameters<typeof mockApi>[0];
}

/**
 * An API with a list of workspaces that changes when one is deleted, for the person who is signed
 * in at the start. A code or a password signs in the person whose address it was sent with.
 */
export function ingestServer({
  user = ann,
  jobs = [],
  uploads = [],
  overrides = {},
}: ServerOptions = {}) {
  let list = [...uploads];
  let me = user;
  const owner = user ?? ann;
  const own = () => (me?.id === owner.id ? list : []);
  const guarded = (handler: () => unknown) => () =>
    me ? handler() : refuse(401, "sign_in_required", "Sign in to work with your own data sets.");
  let asked = 0;
  const answer = (): WorkspaceList => ({
    workspaces: [...workspaces.workspaces, ...own()],
  });
  const sendCode = ({ init }: Call) => {
    const { email } = JSON.parse(init?.body as string) as { email: string };
    return new Response(
      JSON.stringify({ email, expires_in_seconds: 600, resend_after_seconds: 60 }),
      { status: 202 },
    );
  };
  const signIn = ({ init }: Call) => {
    const { email } = JSON.parse(init?.body as string) as { email: string };
    me = person(email.split("@")[0] ?? "");
    return { user: me };
  };
  const calls = mockApi({
    "/meta/schema": ({ url }) => {
      const id = url.searchParams.get("profile");
      if (id !== WORKSPACE_ID) return fixtures.meta;
      return own().some((w) => w.id === id)
        ? uploadedMeta
        : refuse(404, "unknown_profile", "There is no such data set.");
    },
    "/auth/me": () => ({ user: me }),
    "/auth/otp/request": sendCode,
    "/auth/register": sendCode,
    "/auth/password/forgot": sendCode,
    "/auth/otp/verify": signIn,
    "/auth/register/verify": signIn,
    "/auth/login": signIn,
    "/auth/password/reset": signIn,
    "/auth/logout": () => {
      me = null;
      return new Response(null, { status: 204 });
    },
    "/workspaces": answer,
    [`/workspaces/${WORKSPACE_ID}`]: guarded(() => {
      list = list.filter((w) => w.id !== WORKSPACE_ID);
      return new Response(null, { status: 204 });
    }),
    "/ingest/upload": guarded(() => upload),
    "/ingest/run": guarded(() => ({
      job_id: "job1",
      workspace_id: WORKSPACE_ID,
      status: "queued",
    })),
    "/ingest/jobs/job1": guarded(() => {
      const next = jobs[Math.min(asked, jobs.length - 1)] ?? jobAt("running", "raw");
      asked += 1;
      const job = typeof next === "function" ? next() : next;
      if ((job as IngestJob).status === "succeeded" && list.length === 0) list = [uploaded];
      return job;
    }),
    ...overrides,
  });
  const to = (route: string): Call[] => calls.filter((c) => c.url.pathname === `/api/v1${route}`);
  return {
    calls,
    to,
    publish: () => {
      list = [uploaded];
    },
    /** What another tab of the browser does to the session. */
    become: (next: User | null) => {
      me = next;
    },
  };
}

export const wizard = () => screen.findByRole("dialog", { name: "Upload dataset" });
export const file = (name = "orders.csv") => new File(["day;team;total"], name);
export const button = (name: string) => screen.findByRole("button", { name });
export const currentStep = () =>
  screen.getAllByRole("listitem").find((li) => li.getAttribute("aria-current") === "step");

export async function openWizard(options?: ServerOptions) {
  const server = ingestServer(options);
  const user = userEvent.setup();
  const view = renderApp("/quality");
  await user.click(await button("Upload dataset"));
  await wizard();
  return { ...server, ...view, user };
}

export const give = async (user: UserEvent, f = file()) => {
  await user.upload(await screen.findByLabelText("File to upload"), f);
};

/** Up to step 2. */
export async function mapped(options?: ServerOptions) {
  const view = await openWizard(options);
  await give(view.user);
  await screen.findByRole("heading", { name: "Map the columns" });
  return view;
}

/** Up to step 3. */
export async function building(options?: ServerOptions) {
  const view = await mapped(options);
  await view.user.click(await button("Build workspace"));
  await screen.findByRole("heading", { name: "Build & verify" });
  return view;
}
