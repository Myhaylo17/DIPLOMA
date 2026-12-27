import { HATCH, type Hatch, hatchSegments, NEUTRAL_FILL } from "./surface";

/** The legend swatch of a hatch: the same lines as in the chart. */
export function Swatch({ hatch }: { hatch: Hatch }) {
  const [w, h] = [22, 14];
  const lines = hatchSegments(w, h, hatch, 5);
  return (
    <svg aria-hidden width={w} height={h} className="shrink-0 rounded-xs border border-line">
      <rect width={w} height={h} fill={NEUTRAL_FILL} />
      <path
        d={lines.map(([a, b, c, d]) => `M${a} ${b}L${c} ${d}`).join("")}
        strokeWidth={1}
        stroke={HATCH}
        fill="none"
      />
    </svg>
  );
}
