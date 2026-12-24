"use client";

import { AgentMap } from "@/components/agent-map";
import { AiKey } from "@/components/ai-key";
import { Controls } from "@/components/controls";
import { DeploymentReport, Log, YourTurn } from "@/components/results";
import { readSignals, Track } from "@/components/track";
import { useSession } from "@/lib/session";
import { useReveal } from "@/lib/use-reveal";

export default function ControlRoom() {
  const { state } = useSession();
  const { events, artifacts } = state;
  const steps = useReveal(state.steps);
  const caughtUp = steps.length === state.steps.length;
  const prs = artifacts.pr ?? [];
  const deployments = caughtUp ? (artifacts.deploy ?? []) : [];
  const tickets = caughtUp ? (artifacts.jira ?? []) : [];
  const messages = caughtUp ? (artifacts.slack ?? []) : [];

  return (
    <>
      <div className="intro">
        <h1>Break a deploy and watch the agents deal with it</h1>
        <p>
          This is your own private sandbox. The agents, the queue and the retries are real. Jira, Notion, Slack and
          the deploy target are simulated.
        </p>
      </div>

      <div className="panel">
        <Track signals={readSignals(events, steps, prs)} />
        {caughtUp && <YourTurn prs={prs} events={events} />}
      </div>

      <div className="desk">
        <div>
          <Controls />
          <AiKey />
        </div>
        <div>
          <AgentMap events={events} steps={steps} prs={prs} acting={state.steps[state.steps.length - steps.length - 1]?.agent} />
          <Log steps={steps} />
        </div>
      </div>

      {deployments.length > 0 && (
        <section className="shelf">
          <h2>Deployments</h2>
          {deployments.slice(0, 5).map((d) => (
            <DeploymentReport key={d.key} deployment={d} />
          ))}
        </section>
      )}

      {(tickets.length > 0 || messages.length > 0) && (
        <div className="outbox">
          <section>
            <h2>Tickets</h2>
            <ul className="rows">
              {tickets.slice(0, 8).map((t) => (
                <li key={t.key}>
                  <strong>{t.key}</strong>
                  <span>{t.summary}</span>
                  <span className="quiet">{t.status}</span>
                </li>
              ))}
            </ul>
          </section>
          <section>
            <h2>Slack messages</h2>
            <ul className="rows">
              {messages.slice(0, 8).map((m) => (
                <li key={m.key}>
                  <strong>{m.channel}</strong>
                  <span>{m.text}</span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </>
  );
}
