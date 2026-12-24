"use client";

import { useState } from "react";
import type { AiStatus } from "@/lib/api";
import { useSession } from "@/lib/session";
import { useAction } from "@/lib/use-action";

const NOW: Record<AiStatus["source"], string> = {
  visitor: "Gemini answers with your key.",
  site: "Gemini answers with this site's key, which all visitors share.",
  rules: "No AI model is connected. Built-in rules diagnose failures instead.",
};

/** Lets visitors use their own Gemini key. The page itself never stores it. */
export function AiKey() {
  const { state, status, call } = useSession();
  const { busy, error, run } = useAction();
  const [key, setKey] = useState("");
  const { source, problem, can_add_key } = state.ai;
  if (status !== "ready" || !can_add_key) return null;

  return (
    <section className="ai-key">
      <h2>AI model</h2>
      <p>{NOW[source]}</p>
      {problem && (
        <p role="alert" className="problem">
          {problem} Built-in rules were used instead.
        </p>
      )}
      {source === "visitor" ? (
        <button type="button" disabled={busy} onClick={() => void run(() => call("/sandbox/ai-key/remove", {}))}>
          Remove my key
        </button>
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(() => call("/sandbox/ai-key", { key })).then((saved) => saved && setKey(""));
          }}
        >
          <label>
            Your Gemini key
            <input
              type="password"
              autoComplete="off"
              spellCheck={false}
              required
              maxLength={200}
              value={key}
              onChange={(event) => setKey(event.target.value)}
              aria-describedby="ai-key-help"
            />
            <span className="hint" id="ai-key-help">
              Used for this sandbox only and held in the server&apos;s memory, never saved. It is dropped after an hour
              without use.{" "}
              <a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer">
                Get a free key
              </a>
            </span>
          </label>
          <button disabled={busy}>Use my key</button>
        </form>
      )}
      {error && (
        <p role="alert" className="problem">
          {error}
        </p>
      )}
    </section>
  );
}
