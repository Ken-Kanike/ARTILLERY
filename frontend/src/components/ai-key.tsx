"use client";

import Link from "next/link";
import type { AiStatus } from "@/lib/api";
import { useSession } from "@/lib/session";

export function answersFrom({ source, provider, model }: AiStatus): string {
  if (source === "visitor") return `${model} answers, through your ${provider} key.`;
  if (source === "site") return "Gemini answers with this site's key, which all visitors share.";
  return "No AI model is connected, so built-in rules diagnose failures.";
}

/** One line on which model answers, with the way to change it. */
export function AiKey() {
  const { state, status } = useSession();
  const { source, problem, can_add_key } = state.ai;
  if (status !== "ready" || !can_add_key) return null;
  return (
    <section className="ai-key">
      <h2>AI model</h2>
      <p>{answersFrom(state.ai)}</p>
      {problem && (
        <p role="alert" className="problem">
          {problem} Built-in rules were used instead.
        </p>
      )}
      <p>
        <Link href="/models">{source === "visitor" ? "Change model or key" : "Use your own key"}</Link>
      </p>
    </section>
  );
}
