import type { QualitySummary } from "@/api/types";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, SankeySeriesOption } from "@/components/chart/echarts";
import { byUnit, EMPTY, percent } from "@/lib/format";
import { color } from "@/theme/tokens";

const KIND_COLOR: Record<string, string> = {
  gate: color.accent,
  silver: color.positive,
  quarantine: color.quarantine,
};
const colorOf = (kind: string | undefined) => KIND_COLOR[kind ?? ""] ?? color.basePeriod;

/** Rows from bronze through the gate to silver or to the reason they were set aside. */
export function sankeyOption(data: QualitySummary): ChartOption {
  const { nodes, links } = data.sankey;
  // A rule without rows would only add a label to the picture; the rules table lists it.
  const used = links.filter((l) => l.rows.value > 0);
  const nodeOf = new Map(nodes.map((n) => [n.id, n]));
  const labelOf = (id: string) => nodeOf.get(id)?.label ?? id;
  const rowsOf = (id: string) => {
    const into = used.filter((l) => l.target === id);
    const flows = into.length > 0 ? into : used.filter((l) => l.source === id);
    return flows.reduce((sum, l) => sum + l.rows.value, 0);
  };
  const shown = nodes.filter((n) => used.some((l) => l.source === n.id || l.target === n.id));

  const flow: SankeySeriesOption = {
    type: "sankey",
    left: 4,
    right: 210,
    top: 8,
    bottom: 8,
    nodeWidth: 12,
    nodeGap: 16,
    draggable: false,
    layoutIterations: 0,
    emphasis: { focus: "adjacency" },
    label: { color: color.ink, fontSize: 12 },
    data: shown.map((n) => ({
      name: n.id,
      itemStyle: { color: colorOf(n.kind), borderWidth: 0 },
      label: { formatter: `${n.label}  ${byUnit(rowsOf(n.id), "count")}` },
    })),
    links: used.map((l) => ({
      source: l.source,
      target: l.target,
      value: l.rows.value,
      explainKey: l.rows.explain_key,
      lineStyle: { color: colorOf(nodeOf.get(l.target)?.kind), opacity: 0.28 },
    })),
  };

  return {
    tooltip: {
      trigger: "item",
      formatter: (params) => {
        const item = Array.isArray(params) ? params[0] : params;
        if (!item || item.dataType !== "edge") return "";
        const link = used[item.dataIndex];
        if (!link) return "";
        const rule = data.rules.find((r) => r.code === link.rule_code);
        return tooltipHtml({
          title: `${labelOf(link.source)} → ${labelOf(link.target)}`,
          rows: [
            { label: "Rows", value: byUnit(link.rows.value, "count") },
            {
              label: "Share of the batch",
              value: link.share_of_batch
                ? percent(link.share_of_batch.value, { digits: 2 })
                : EMPTY,
            },
          ],
          source: rule ? `${rule.code}: ${rule.description}` : "row counts of the load",
          trust: "exact count, every incoming row takes one path",
        });
      },
    },
    series: [flow],
  };
}
