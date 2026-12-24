import { useEffect, useState } from "react";
import type { Step } from "./api";

/**
 * Agents finish in milliseconds, too fast to follow. This shows their steps
 * one by one. The durations on screen stay the real ones.
 */
export function useReveal(steps: Step[]): Step[] {
  const newest = steps[0]?.id ?? 0;
  const [shown, setShown] = useState<number | null>(null);

  useEffect(() => {
    if ((shown ?? 0) >= newest) return;
    // Show everything at once if it is old news, or if motion is unwelcome.
    const oldNews = shown === null && Date.now() - Date.parse(steps[0].created_at) > 15_000;
    const instant = oldNews || matchMedia("(prefers-reduced-motion: reduce)").matches;
    const next = instant ? newest : (steps.findLast((s) => s.id > (shown ?? 0))?.id ?? newest);
    const timer = setTimeout(() => setShown(next), instant ? 0 : 280);
    return () => clearTimeout(timer);
  }, [shown, newest, steps]);

  return steps.filter((s) => s.id <= (shown ?? 0));
}
