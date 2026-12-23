import { type FitViewOptions, Panel as FlowPanel, useReactFlow } from "@xyflow/react";
import { Maximize, Minus, Plus } from "lucide-react";
import { useEffect } from "react";

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

interface FlowViewportProps {
  /** Size of the canvas: the graph is fitted again when it changes. */
  width: number;
  height: number;
  fit: FitViewOptions;
  fitLabel: string;
}

/** Zoom buttons of a React Flow canvas, and a new fit whenever the canvas gets another size. */
export function FlowViewport({ width, height, fit, fitLabel }: FlowViewportProps) {
  const flow = useReactFlow();
  const duration = reducedMotion() ? 0 : 200;
  useEffect(() => {
    // After React Flow has measured the new size itself.
    const frame = requestAnimationFrame(() => {
      void flow.fitView(fit);
    });
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [flow, fit, width, height]);

  const buttons = [
    { label: "Zoom out", icon: Minus, act: () => flow.zoomOut({ duration }) },
    { label: "Zoom in", icon: Plus, act: () => flow.zoomIn({ duration }) },
    { label: fitLabel, icon: Maximize, act: () => flow.fitView({ ...fit, duration }) },
  ];
  return (
    <FlowPanel position="bottom-left" className="m-3!">
      <div
        role="group"
        aria-label="Zoom"
        data-print="hide"
        className="flex overflow-hidden rounded-md border border-line bg-surface shadow-sm"
      >
        {buttons.map(({ label, icon: Icon, act }) => (
          <button
            key={label}
            type="button"
            aria-label={label}
            className="flex size-7 items-center justify-center border-r border-line text-ink-muted last:border-r-0 hover:bg-accent-tint hover:text-ink focus-visible:-outline-offset-2"
            onClick={() => void act()}
          >
            <Icon aria-hidden className="size-3.5" />
          </button>
        ))}
      </div>
    </FlowPanel>
  );
}
