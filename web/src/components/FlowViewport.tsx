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
  /**
   * Smallest zoom at which the text can be read. A graph that needs less starts at its top left
   * corner in this zoom and is moved by hand; "Fit" still shows all of it.
   */
  legible?: number;
}

const START = 12;

/** Zoom buttons of a React Flow canvas, and a new fit whenever the canvas gets another size. */
export function FlowViewport({ width, height, fit, fitLabel, legible = 0 }: FlowViewportProps) {
  const flow = useReactFlow();
  const duration = reducedMotion() ? 0 : 200;
  useEffect(() => {
    let cancelled = false;
    const readable = async (options: FitViewOptions) => {
      await flow.fitView(options);
      return cancelled || flow.getZoom() >= legible;
    };
    const show = async () => {
      const { nodes, ...whole } = fit;
      // Going closer to some nodes is only worth the lost overview when the whole is too small.
      if (nodes && legible > 0 && (await readable(whole))) return;
      if (await readable(fit)) return;
      const box = flow.getNodesBounds(nodes?.map((n) => n.id) ?? flow.getNodes());
      void flow.setViewport({
        x: START - box.x * legible,
        y: START - box.y * legible,
        zoom: legible,
      });
    };
    // After React Flow has measured the new size itself.
    const frame = requestAnimationFrame(() => {
      void show();
    });
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
    };
  }, [flow, fit, legible, width, height]);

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
