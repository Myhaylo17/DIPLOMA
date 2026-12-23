import "@testing-library/jest-dom/vitest";
import { setCurrency } from "@/lib/format";
import meta from "./fixtures/meta.json";

// The shell sets the currency from the profile; unit tests of formatting run without the shell.
beforeEach(() => {
  setCurrency(meta.currency.symbol);
});

// jsdom has no layout: give observers and media queries that do nothing.
class NoopObserver {
  observe() {
    /* no layout in jsdom */
  }
  unobserve() {
    /* no layout in jsdom */
  }
  disconnect() {
    /* no layout in jsdom */
  }
}
vi.stubGlobal("ResizeObserver", NoopObserver);
vi.stubGlobal("matchMedia", (query: string) => ({
  matches: query.includes("reduce"),
  media: query,
  addEventListener: () => undefined,
  removeEventListener: () => undefined,
}));
// ECharts measures text on a canvas; without one it falls back to an estimate.
HTMLCanvasElement.prototype.getContext = () => null;
Object.defineProperty(HTMLElement.prototype, "clientWidth", { value: 800, configurable: true });
Object.defineProperty(HTMLElement.prototype, "clientHeight", { value: 300, configurable: true });
// Radix pointer handling uses APIs jsdom lacks.
Element.prototype.scrollIntoView = () => undefined;
Element.prototype.hasPointerCapture = () => false;
