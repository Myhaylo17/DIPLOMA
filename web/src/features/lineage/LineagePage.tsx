import { Switch } from "radix-ui";
import { useId } from "react";
import { useLineageQuery } from "@/api/queries";
import type { LineageResponse } from "@/api/types";
import { Badge } from "@/components/Badge";
import { type Column, DataTable } from "@/components/DataTable";
import { Panel } from "@/components/Panel";
import { ErrorState, LoadingState, QueryState } from "@/components/QueryState";
import { Select } from "@/components/Select";
import { cn } from "@/lib/utils";
import { useApp } from "@/state/appContext";
import { BlastTables, RulesPanel, Summary } from "./BlastPanel";
import { badgeOf, metricOf, phantomCase, spreadOf } from "./blast";
import { type EdgeKind, Graph, layerTitle, type NodeView } from "./Graph";
import type { LineageNode } from "./layout";
import { useBlast } from "./useBlast";

type SchemaColumn = LineageNode["columns"][number];

function Neighbours({
  title,
  links,
  onSelect,
}: {
  title: string;
  links: { id: string; label: string; note: string }[];
  onSelect: (id: string) => void;
}) {
  return (
    <section aria-label={title}>
      <h3 className="mb-1 text-xs font-semibold text-ink-muted">{title}</h3>
      {links.length === 0 ? (
        <p className="text-sm text-ink-muted">Nothing.</p>
      ) : (
        <ul className="space-y-1">
          {links.map((l) => (
            <li key={l.id} className="text-sm">
              <button
                type="button"
                className="rounded-xs font-mono text-xs font-medium text-accent hover:underline"
                onClick={() => {
                  onSelect(l.id);
                }}
              >
                {l.label}
              </button>
              <span className="block text-xs text-ink-muted">{l.note}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Inspector({
  data,
  node,
  onSelect,
}: {
  data: LineageResponse;
  node: LineageNode;
  onSelect: (id: string) => void;
}) {
  const label = (id: string) => data.nodes.find((n) => n.id === id)?.label ?? id;
  const links = (side: "source" | "target") => {
    const other = side === "source" ? "target" : "source";
    return data.edges
      .filter((e) => e[other] === node.id)
      .map((e) => ({ id: e[side], label: label(e[side]), note: e.note }));
  };
  const columns: Column<SchemaColumn>[] = [
    {
      id: "name",
      header: "Column",
      sort: (c) => c.name,
      render: (c) => (
        <span className="font-mono text-xs">
          {c.name}
          {node.key.includes(c.name) && (
            <Badge tone="accent" className="ml-2 font-sans">
              key
            </Badge>
          )}
        </span>
      ),
    },
    {
      id: "type",
      header: "Type",
      sort: (c) => c.type,
      render: (c) => <span className="font-mono text-xs whitespace-nowrap">{c.type}</span>,
    },
    {
      id: "nullable",
      header: "Empty allowed",
      sort: (c) => (c.nullable ? "yes" : "no"),
      render: (c) => (c.nullable ? "yes" : "no"),
    },
    {
      id: "description",
      header: "Meaning",
      value: (c) => c.description,
      render: (c) => c.description,
    },
  ];
  return (
    <Panel
      title={<span className="font-mono">{node.label}</span>}
      hint={`${layerTitle(node.layer)} · ${node.description}`}
    >
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0">
          {node.columns.length > 0 ? (
            <DataTable
              columns={columns}
              rows={node.columns}
              rowKey={(c) => c.name}
              caption={`Columns of ${node.label}`}
              exportName={`schema ${node.label}`}
              exportScope={{ stored: true, facts: [["Table", node.id]] }}
            />
          ) : (
            <p className="text-sm text-ink-muted">This node has no columns of its own.</p>
          )}
        </div>
        <div className="space-y-4">
          <Neighbours title="Reads from" links={links("source")} onSelect={onSelect} />
          <Neighbours title="Feeds" links={links("target")} onSelect={onSelect} />
          <p className="text-xs text-ink-muted">
            Dependencies are recorded between tables, not between single columns.
          </p>
        </div>
      </div>
    </Panel>
  );
}

function Lineage({ data }: { data: LineageResponse }) {
  const { url } = useApp();
  const named = url.get("node");
  const node = data.nodes.find((n) => n.id === named);
  const impactMode = url.get("impact") === "1";
  const related = useLineageQuery(url.profile, node?.id);
  const answer = node && related.data?.impact_of === node.id ? related.data : null;
  const switchId = useId();
  const rules = useBlast();
  const blast = rules.selection?.blast ?? null;
  const simulating = rules.picked.length > 0;

  const select = (id: string) => {
    url.patch({ node: id === named ? undefined : id });
  };
  const impacted = new Set(answer?.impacted ?? []);
  const upstream = new Set(answer?.upstream ?? []);
  const impactState = (id: string): NodeView["state"] => {
    if (!node || !answer) return id === node?.id ? "selected" : "idle";
    if (id === node.id) return "selected";
    if (impacted.has(id)) return impactMode ? "impacted" : "related";
    return !impactMode && upstream.has(id) ? "related" : "dimmed";
  };
  const reached = new Map(blast?.nodes.map((n) => [n.id, n]));
  const spread = spreadOf(blast?.edges ?? []);
  // The rule selection drives the graph; a chosen node only gets a frame and opens the inspector.
  const viewOf = (id: string): NodeView => {
    const hit = reached.get(id);
    if (blast && hit) {
      return {
        state: hit.status,
        chosen: id === node?.id,
        badge: badgeOf(hit, metricOf(blast.metrics, hit), rules.picked.length),
      };
    }
    const state = impactState(id);
    return { state, chosen: state === "selected", badge: null };
  };
  /** An edge is lit when both of its ends belong to what is shown. */
  const edgeOf = (source: string, target: string): EdgeKind => {
    if (blast) return spread.has(`${source}>${target}`) ? "blast" : "plain";
    const shown =
      Boolean(answer) && impactState(source) !== "dimmed" && impactState(target) !== "dimmed";
    return shown ? "lit" : "plain";
  };
  const affected = data.nodes.filter((n) => impacted.has(n.id));

  return (
    <div className="space-y-4">
      <div className="grid items-start gap-4 lg:max-[1399px]:grid-cols-2 min-[1400px]:grid-cols-[minmax(0,1fr)_22rem]">
        <Panel
          className="lg:max-[1399px]:col-span-2"
          title="Path of the data"
          hint="Choose a node to see what it is built from and what is built from it."
          bodyClassName="p-0"
          actions={
            <>
              <Select
                label="Node"
                value={node?.id ?? ""}
                options={[
                  { value: "", label: "None selected" },
                  ...data.nodes.map((n) => ({
                    value: n.id,
                    label: `${n.label} · ${layerTitle(n.layer)}`,
                  })),
                ]}
                onChange={(id) => {
                  url.patch({ node: id || undefined });
                }}
              />
              <span className="flex items-center gap-2 text-sm">
                <Switch.Root
                  id={switchId}
                  checked={impactMode}
                  disabled={simulating}
                  onCheckedChange={(on) => {
                    url.patch({ impact: on ? "1" : undefined });
                  }}
                  className="relative h-5 w-9 rounded-full border border-line-strong bg-sunken data-[state=checked]:border-accent data-[state=checked]:bg-accent disabled:opacity-50"
                >
                  <Switch.Thumb className="block size-3.5 translate-x-0.5 rounded-full bg-line-strong transition-transform data-[state=checked]:translate-x-4.5 data-[state=checked]:bg-white" />
                </Switch.Root>
                <label htmlFor={switchId}>
                  Impact Mode
                  {simulating && (
                    <span className="block text-xs text-ink-muted">paused: rules are on</span>
                  )}
                </label>
              </span>
            </>
          }
        >
          <Graph
            data={data}
            viewOf={viewOf}
            edgeOf={edgeOf}
            dimming={Boolean(answer) || Boolean(blast)}
            focus={blast?.nodes.filter((n) => n.status !== "unaffected").map((n) => n.id) ?? []}
            onSelect={select}
          />
          {blast && (
            <p
              data-testid="blast-legend"
              className="border-t border-line px-4 py-2 text-xs text-ink-muted"
            >
              Dashed arrows: where the rows would travel from the gate. Solid frame: the size is
              known (▲ more, ▼ fewer). Dashed frame: reached, size not known. Faded: not affected.
            </p>
          )}
        </Panel>
        <div
          className={cn(
            "min-w-0 min-[1400px]:col-start-2 min-[1400px]:row-span-3 min-[1400px]:row-start-1",
            !simulating && "lg:max-[1399px]:col-span-2",
          )}
        >
          {rules.catalogueQuery.isError ? (
            <ErrorState
              error={rules.catalogueQuery.error}
              onRetry={() => void rules.catalogueQuery.refetch()}
            />
          ) : !rules.catalogue ? (
            <LoadingState height={240} />
          ) : (
            <RulesPanel
              rules={rules.catalogue.rules}
              measure={rules.catalogue.measure_label}
              picked={rules.picked}
              unknown={rules.unknown}
              onToggle={rules.toggle}
              onClear={rules.clear}
              onDropUnknown={rules.keepKnown}
            />
          )}
        </div>
        {simulating && (
          <div className="min-w-0 min-[1400px]:col-start-1 min-[1400px]:row-start-2">
            {rules.selectionQuery.isError && (
              <ErrorState
                error={rules.selectionQuery.error}
                onRetry={() => void rules.selectionQuery.refetch()}
              />
            )}
            {!rules.selection && !rules.selectionQuery.isError && <LoadingState height={200} />}
            {rules.selection?.blast && (
              <Summary
                response={rules.selection}
                phantom={phantomCase(rules.selection.blast.totals, rules.selection.measure)}
                updating={rules.updating}
              />
            )}
          </div>
        )}
        {blast && (
          <BlastTables
            blast={blast}
            className="lg:max-[1399px]:col-span-2 min-[1400px]:col-start-1"
          />
        )}
      </div>
      {node && !answer && related.isError && (
        <ErrorState error={related.error} onRetry={() => void related.refetch()} />
      )}
      {impactMode && !simulating && !(node && related.isError) && (
        <p role="status" className="rounded border border-line bg-surface px-4 py-3 text-sm">
          {!node
            ? "Impact Mode: choose a node to list everything that would be affected by a change of it."
            : !answer
              ? `Looking up what is built from ${node.label}…`
              : affected.length === 0
                ? `Nothing is built from ${node.label}.`
                : `A change of ${node.label} affects ${affected.length}: ${affected.map((n) => n.label).join(", ")}.`}
        </p>
      )}
      {node && <Inspector data={data} node={node} onSelect={select} />}
      <Panel
        title="Profile definition"
        hint="The YAML file that names this domain: dimensions, measures, rules and pages."
        actions={<Badge>Read-only</Badge>}
      >
        <pre
          tabIndex={0}
          aria-label="Profile definition, read-only"
          className="max-h-96 overflow-auto rounded border border-line bg-sunken p-3 font-mono text-xs leading-relaxed"
        >
          {data.profile_yaml}
        </pre>
      </Panel>
    </div>
  );
}

export function LineagePage() {
  const { url } = useApp();
  const query = useLineageQuery(url.profile);
  return (
    <QueryState query={query} height={560}>
      {(d) => <Lineage data={d} />}
    </QueryState>
  );
}
