"use client";

import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { AgentMap } from "@/components/agent-map";
import { AiKey } from "@/components/ai-key";
import { useSession } from "@/lib/session";
import { useAction } from "@/lib/use-action";

interface Turn {
  role: "user" | "assistant";
  content: string;
  sources?: string[];
}

const QUESTIONS = [
  "Who is on call for PaymentService?",
  "What does APIGateway depend on?",
  "Who is on team Platform?",
  "Why did the last deployment fail?",
];

export default function Ask() {
  const { call, state } = useSession();
  const { busy, error, run } = useAction();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let current = true;
    call<{ turns: Turn[] }>("/chat").then(
      (earlier) => current && setTurns((now) => (now.length ? now : earlier.turns)),
      () => {},
    );
    return () => {
      current = false;
    };
  }, [call]);

  useEffect(() => {
    if (turns.length) end.current?.scrollIntoView({ block: "end" });
  }, [turns]);

  const ask = async (query: string) => {
    if (!query.trim() || busy) return;
    setText("");
    setTurns((now) => [...now, { role: "user", content: query }]);
    const sent = await run(async () => {
      const { answer, sources } = await call<{ answer: string; sources: string[] }>("/chat", { query });
      setTurns((now) => [...now, { role: "assistant", content: answer, sources }]);
    });
    if (!sent) {
      setTurns((now) => now.slice(0, -1));
      setText(query);
    }
  };

  return (
    <div className="ask">
      <div className="intro">
        <h1>Ask about your sandbox</h1>
        <p>Answers come from the organization and from what the agents did in this session.</p>
      </div>
      {turns.length === 0 && (
        <ul className="questions">
          {QUESTIONS.map((q) => (
            <li key={q}>
              <button type="button" disabled={busy} onClick={() => void ask(q)}>
                {q}
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="turns" aria-live="polite">
        {turns.map((turn, i) => (
          <div key={i} className={`said said-${turn.role}`}>
            {turn.role === "user" ? <p>{turn.content}</p> : <ReactMarkdown>{turn.content.replace(/\n(?!\n|- )/g, "\n\n")}</ReactMarkdown>}
            {turn.sources && turn.sources.length > 0 && <p className="quiet">From: {turn.sources.join(", ")}</p>}
          </div>
        ))}
        {busy && <p className="quiet">Looking it up…</p>}
        <div ref={end} />
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void ask(text);
        }}
      >
        <label>
          Your question
          <input value={text} onChange={(e) => setText(e.target.value)} maxLength={500} />
        </label>
        <button className="primary" disabled={busy || !text.trim()}>
          Ask
        </button>
      </form>
      {error && <p role="alert" className="problem">{error}</p>}
      <AiKey />
      <AgentMap events={state.events} steps={state.steps} prs={state.artifacts.pr} asking={busy} />
    </div>
  );
}
