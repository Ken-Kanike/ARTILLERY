import { useState } from "react";

/** Runs one request at a time and keeps its error message for display. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (task: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      await task();
      return true;
    } catch (reason) {
      setError(
        reason instanceof TypeError || (reason instanceof DOMException && reason.name === "TimeoutError")
          ? "The server could not be reached. Try again in a moment."
          : (reason as Error).message,
      );
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}
