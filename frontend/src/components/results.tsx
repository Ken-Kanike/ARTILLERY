"use client";

import type { Deployment, PipelineEvent, PullRequest, Step } from "@/lib/api";
import { useSession } from "@/lib/session";
import { useAction } from "@/lib/use-action";

export const AGENT_NAMES = { triage: "Triage", review: "Review", ops: "Ops" };

/** The one thing the visitor has to decide next, if there is one. */
export function YourTurn({ prs, events }: { prs: PullRequest[]; events: PipelineEvent[] }) {
  const { call } = useSession();
  const { busy, error, run } = useAction();
  const send = (path: string, body: unknown = {}) => void run(() => call(path, body));

  const pr = prs.find((p) => ["in_review", "changes requested", "deploy failed"].includes(p.status));
  const working = pr && events.some((e) => e.key === String(pr.number) && ["queued", "processing"].includes(e.status));
  const dead = events.find((e) => e.status === "dead");
  if ((!pr || working) && !dead) return null;

  return (
    <section className="turn" aria-live="polite">
      {pr && !working && pr.status !== "deploy failed" && (
        <div>
          <p>
            <strong>
              {pr.status === "in_review" ? `${pr.reviewer_name} is assigned to pull request #${pr.number}.` : `Changes were requested on pull request #${pr.number}.`}
            </strong>{" "}
            You decide for them.
          </p>
          <div className="buttons">
            <button className="primary" disabled={busy} onClick={() => send(`/sandbox/prs/${pr.number}/review`, { decision: "approve" })}>
              Approve and deploy
            </button>
            {pr.status === "in_review" && (
              <button disabled={busy} onClick={() => send(`/sandbox/prs/${pr.number}/review`, { decision: "request_changes" })}>
                Request changes
              </button>
            )}
          </div>
        </div>
      )}
      {pr && !working && pr.status === "deploy failed" && (
        <div>
          <p>
            <strong>Pull request #{pr.number} failed to deploy.</strong> Three failures in a row are escalated to the team.
          </p>
          <div className="buttons">
            <button className="primary" disabled={busy} onClick={() => send(`/sandbox/prs/${pr.number}/redeploy`, { fixed: true })}>
              Deploy with the fix
            </button>
            <button disabled={busy} onClick={() => send(`/sandbox/prs/${pr.number}/redeploy`, { fixed: false })}>
              Deploy again without it
            </button>
          </div>
        </div>
      )}
      {dead && (
        <div>
          <p>
            <strong>{dead.key} could not be handled and is parked.</strong> {dead.error}
          </p>
          <div className="buttons">
            <ReplayButton event={dead} />
          </div>
        </div>
      )}
      {error && <p role="alert" className="problem">{error}</p>}
    </section>
  );
}

export function ReplayButton({ event }: { event: PipelineEvent }) {
  const { call } = useSession();
  const { busy, error, run } = useAction();
  return (
    <>
      <button disabled={busy} onClick={() => void run(() => call(`/sandbox/events/${event.event_id}/replay`, {}))}>
        Repair the outage and replay
      </button>
      {error && <p role="alert" className="problem">{error}</p>}
    </>
  );
}

export function Log({ steps }: { steps: Step[] }) {
  const lines = steps.filter((s) => s.name !== "route_event");
  return (
    <section className="log" aria-label="What the agents did">
      <h2>What the agents did</h2>
      {lines.length === 0 ? (
        <p className="empty">Nothing yet. Open a pull request or report a bug, and each step shows up here.</p>
      ) : (
        <ol>
          {lines.map((step) => (
            <li key={step.id} className={step.status === "error" ? "failed" : undefined}>
              <span className="who">{AGENT_NAMES[step.agent]}</span>
              <span>{step.detail}</span>
              <span className="took">{step.duration_ms} ms</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function DeploymentReport({ deployment }: { deployment: Deployment }) {
  const { diagnosis } = deployment;
  return (
    <article className="report">
      <header>
        <h3>{deployment.service}</h3>
        <span className={`state state-${deployment.status.replace(" ", "-")}`}>{deployment.status}</span>
        <span className="quiet">
          commit {deployment.commit.slice(0, 7)}
          {deployment.pr_number ? `, pull request #${deployment.pr_number}` : ""}
        </span>
      </header>
      {deployment.log && (
        <details>
          <summary>Deploy log</summary>
          <pre tabIndex={0}>{deployment.log}</pre>
        </details>
      )}
      {diagnosis && (
        <div className="diagnosis">
          <p>
            <strong>{diagnosis.root_cause}</strong>
          </p>
          <p>{diagnosis.remediation}</p>
          <ul>
            {diagnosis.action_items.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
          <p className="quiet">
            {Math.round(diagnosis.confidence * 100)}% sure, from {diagnosis.engine === "ai" ? "the AI model" : "known failure patterns"}
          </p>
        </div>
      )}
    </article>
  );
}
