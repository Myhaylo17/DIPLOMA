/** The first two steps of the upload wizard, on hand-written answers of the API. */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { IngestRunRequest, IngestUpload } from "@/api/types";
import { ingestLimits } from "@/test/api";
import {
  button,
  currentStep,
  file,
  give,
  mapped,
  openWizard,
  refuse,
  upload,
  WORKSPACE_ID,
} from "@/test/ingest";
import { choose } from "@/test/render";

const ambiguous = (): IngestUpload => ({
  ...upload,
  suggested_mapping: { ...upload.suggested_mapping, date: "sent" },
});

describe("step 1: the file", () => {
  it("names the limits of the server and offers a sample", async () => {
    await openWizard();
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toHaveFocus();
    expect(currentStep()).toHaveTextContent("Upload");
    const zone = await screen.findByRole("button", { name: /^Drop a file/ });
    expect(zone).toHaveAccessibleDescription(/Up to 2 GB, 15,000,000 rows and 100 columns/);
    expect(zone).toHaveAccessibleDescription(
      /For more than 2,000,000 rows use \.csv\.gz or \.parquet/,
    );
    expect(screen.getByLabelText("File to upload")).toHaveAttribute(
      "accept",
      ".csv,.csv.gz,.gz,.parquet,.json,.jsonl,.ndjson",
    );
    expect(screen.getByRole("link", { name: "Download sample CSV" })).toHaveAttribute(
      "href",
      "/api/v1/ingest/sample",
    );
    expect(screen.getByText(/base data set is protected and never changes/)).toBeVisible();
  });

  it("refuses a wrong type and a file that is too large before anything is sent", async () => {
    const { to } = await openWizard();
    const zone = await screen.findByRole("button", { name: /^Drop a file/ });
    const drop = (files: File[]) => fireEvent.drop(zone, { dataTransfer: { files } });
    drop([file("orders.xlsx")]);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "“orders.xlsx” cannot be read. Save it as .csv, .csv.gz, .parquet, .json, .jsonl or .ndjson",
    );
    drop([file("orders.json.gz")]);
    expect(await screen.findByRole("alert")).toHaveTextContent("“orders.json.gz” cannot be read");
    const large = file("LARGE.CSV.GZ");
    Object.defineProperty(large, "size", { value: ingestLimits.max_bytes * 1.5 });
    drop([large]);
    expect(await screen.findByRole("alert")).toHaveTextContent("has 3 GB; the limit is 2 GB");
    expect(zone).toHaveAccessibleDescription(/the limit is 2 GB\. Choose/);
    drop([file(), file()]);
    expect(await screen.findByRole("alert")).toHaveTextContent("one file at a time");
    expect(to("/ingest/upload")).toHaveLength(0);
  });

  it("can ask for the limits again when they did not load", async () => {
    let broken = true;
    const { user } = await openWizard({
      overrides: {
        "/ingest/limits": () => (broken ? refuse(500, "internal_error", "Boom.") : ingestLimits),
      },
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Boom.");
    broken = false;
    await user.click(await button("Try again"));
    expect(await screen.findByRole("button", { name: /^Drop a file/ })).toBeVisible();
  });

  it("says in words that a file is over the zone", async () => {
    await openWizard();
    const zone = await screen.findByRole("button", { name: /^Drop a file/ });
    fireEvent.dragOver(zone);
    expect(zone).toHaveTextContent("Release to upload the file");
    fireEvent.dragLeave(zone);
    expect(zone).toHaveTextContent("Drop a file here");
  });

  it("sends one part without a Content-Type of its own and can be cancelled", async () => {
    const { user, to } = await openWizard({
      overrides: {
        "/ingest/upload": ({ init }) =>
          new Promise((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => {
              reject(new DOMException("Aborted", "AbortError"));
            });
          }),
      },
    });
    await give(user);
    expect(await screen.findByText(/^Reading “orders.csv”/)).toBeVisible();
    const init = to("/ingest/upload")[0]?.init;
    expect(init?.headers).toBeUndefined();
    expect([...(init?.body as FormData).keys()]).toEqual(["file"]);
    await user.click(await button("Cancel"));
    expect(init?.signal?.aborted).toBe(true);
    expect(await screen.findByRole("button", { name: /^Drop a file/ })).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows an error of the API in its own words and sends the same file again", async () => {
    const answers = [refuse(429, "too_many_uploads", "Too many files wait."), upload];
    const { user } = await openWizard({ overrides: { "/ingest/upload": () => answers.shift() } });
    await give(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many files wait.");
    await user.click(await button("Try again"));
    expect(await screen.findByRole("heading", { name: "Map the columns" })).toHaveFocus();
  });

  it("does not offer to repeat what is wrong with the file itself", async () => {
    const { user } = await openWizard({
      overrides: { "/ingest/upload": () => refuse(422, "nested_data", "A row holds a list.") },
    });
    await give(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("A row holds a list.");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });
});

describe("step 2: the mapping", () => {
  const body = (view: Awaited<ReturnType<typeof mapped>>) =>
    JSON.parse(view.to("/ingest/run")[0]?.init?.body as string) as IngestRunRequest;

  it("starts from the suggestion and sends it", async () => {
    const view = await mapped();
    expect(currentStep()).toHaveTextContent("Map columns");
    expect(await screen.findByRole("combobox", { name: "Date: day" })).toBeVisible();
    expect(screen.getAllByText("Required")).toHaveLength(2);
    expect(screen.getByText("Map exactly one of these 2 fields")).toBeVisible();
    expect(
      screen.getByText(/orders.csv · 2 KB · 1,204 rows · 6 columns · separated by semicolon/),
    ).toBeVisible();
    // The only format the column fits is stated, not asked.
    expect(screen.queryByRole("combobox", { name: /^Date format/ })).toBeNull();
    const preview = screen.getByRole("region", { name: "First 2 rows of the file" });
    expect(
      within(preview).getByRole("columnheader", { name: /^total.*Used for/ }),
    ).toHaveTextContent("Total amount");
    await view.user.click(await button("Build workspace"));
    await screen.findByRole("heading", { name: "Build & verify" });
    expect(body(view)).toMatchObject({
      column_mapping: upload.suggested_mapping,
      date_format: "dmy_dot",
      currency: "UAH",
      workspace_name: "orders",
    });
  });

  it("says why it cannot go on and leads to the field", async () => {
    const { user, to } = await mapped();
    await choose(user, "Segment", "Not mapped");
    const build = await button("Build workspace");
    expect(build).toHaveAttribute("aria-disabled", "true");
    expect(build).toHaveAccessibleDescription(/^Segment: Choose a column/);
    await user.click(build);
    const field = screen.getByRole("combobox", { name: /^Segment/ });
    expect(field).toHaveFocus();
    expect(field).toBeInvalid();
    expect(field).toHaveAccessibleDescription("About Segment. Choose a column.");
    expect(to("/ingest/run")).toHaveLength(0);
  });

  it("wants exactly one of a group, and each column once", async () => {
    const { user } = await mapped();
    await choose(user, "Price per unit", /^each/);
    const [amount, price] = ["Total amount: total", "Price per unit: each"].map((name) =>
      screen.getByRole("combobox", { name }),
    );
    for (const field of [amount, price]) {
      expect(field).toBeInvalid();
      expect(field).toHaveAccessibleDescription(/Keep one and unmap the rest/);
    }
    await choose(user, "Total amount", "Not mapped");
    expect(price).toBeValid();
    await choose(user, "Second segment", /^team/);
    expect(screen.getByRole("combobox", { name: "Segment: team" })).toBeInvalid();
    expect(screen.getAllByText(/A column can serve one field only/).length).toBeGreaterThan(1);
  });

  it("makes the person choose between date formats", async () => {
    const view = await mapped({ overrides: { "/ingest/upload": ambiguous } });
    const { user } = view;
    expect(
      await screen.findByRole("combobox", { name: "Date format: Choose a format" }),
    ).toBeInvalid();
    await user.click(await button("Build workspace"));
    expect(view.to("/ingest/run")).toHaveLength(0);
    await choose(user, "Date format", "01/31/2024");
    // Another column, another question: the old answer does not carry over.
    await choose(user, "Date:", /^day/);
    await choose(user, "Date:", /^sent/);
    expect(
      await screen.findByRole("combobox", { name: "Date format: Choose a format" }),
    ).toBeInvalid();
    await choose(user, "Date format", "01/31/2024");
    await user.click(await button("Build workspace"));
    await screen.findByRole("heading", { name: "Build & verify" });
    expect(body(view).date_format).toBe("mdy_slash");
  });

  it("asks for the decimal separator when the file does not say", async () => {
    const decimal_separators = [
      { id: ".", label: "Point" },
      { id: ",", label: "Comma" },
    ];
    const open = { ...upload, decimal_separators };
    const view = await mapped({ overrides: { "/ingest/upload": () => open } });
    expect(screen.queryByText(/decimal comma ·|· decimal comma/)).toBeNull();
    const name = "Decimal separator: Choose a separator";
    expect(screen.getByRole("combobox", { name })).toBeInvalid();
    await view.user.click(await button("Build workspace"));
    expect(view.to("/ingest/run")).toHaveLength(0);
    await choose(view.user, "Decimal separator", "Comma");
    await view.user.click(await button("Build workspace"));
    await screen.findByRole("heading", { name: "Build & verify" });
    expect(body(view).decimal_separator).toBe(",");
  });

  it("puts a taken name on its field and keeps everything typed", async () => {
    const message = "A workspace with this name exists.";
    const answers = [
      refuse(409, "duplicate_workspace_name", message),
      { job_id: "job1", workspace_id: WORKSPACE_ID, status: "queued" },
    ];
    const { user } = await mapped({ overrides: { "/ingest/run": () => answers.shift() } });
    await choose(user, "Currency", "EUR");
    const name = screen.getByRole("textbox", { name: "Workspace name" });
    await user.clear(name);
    await user.type(name, "Taken{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(name).toHaveFocus();
    expect(name).toBeInvalid();
    expect(name).toHaveAccessibleDescription(/this name exists/);
    expect(name).toHaveValue("Taken");
    expect(screen.getByRole("combobox", { name: "Currency: EUR" })).toBeVisible();
    await user.type(name, " 2");
    expect(screen.queryByRole("alert")).toBeNull();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "Build & verify" })).toHaveFocus();
  });

  it("marks the fields that the server names", async () => {
    const answer = () =>
      refuse(422, "invalid_mapping", "This column does not fit.", { targets: ["quantity"] });
    const { user } = await mapped({ overrides: { "/ingest/run": answer } });
    await user.click(await button("Build workspace"));
    expect(await screen.findByRole("alert")).toHaveTextContent("This column does not fit.");
    expect(screen.getByRole("combobox", { name: /^Quantity/ })).toBeInvalid();
    expect(screen.getByRole("combobox", { name: /^Segment/ })).toBeValid();
  });

  it("goes back to the first step when the file has expired", async () => {
    const answer = () => refuse(404, "unknown_upload", "The upload has expired.");
    const { user } = await mapped({ overrides: { "/ingest/run": answer } });
    await user.click(await button("Build workspace"));
    expect(await screen.findByRole("heading", { name: "Choose a file" })).toHaveFocus();
    expect(screen.getByRole("alert")).toHaveTextContent("The upload has expired.");
  });

  it("keeps the mapping when the window is closed and opened again", async () => {
    const { user } = await mapped();
    await choose(user, "Status", /^team/);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(async () => {
      expect(await button("Upload dataset")).toHaveFocus();
    });
    await user.click(await button("Upload dataset"));
    expect(await screen.findByRole("combobox", { name: "Status: team" })).toBeVisible();
  });
});
