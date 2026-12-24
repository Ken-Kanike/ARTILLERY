"use client";

import { useState } from "react";
import { useSession } from "@/lib/session";
import { useAction } from "@/lib/use-action";

const SERVICES = ["PaymentService", "AuthService", "NotificationService", "APIGateway", "UserService"];

const OUTCOMES = [
  ["port_conflict", "Fails: port already in use"],
  ["missing_config", "Fails: missing environment variable"],
  ["out_of_memory", "Fails: out of memory"],
  ["bad_migration", "Fails: database migration breaks"],
  ["custom", "Fails: with a log I paste"],
  ["healthy", "Works"],
] as const;

const FAULTS = [
  ["", "Nothing, let it run"],
  ["notion_once", "Notion times out once"],
  ["jira_down", "Jira is down"],
] as const;

export function Controls() {
  const [tab, setTab] = useState<"pr" | "bug">("pr");
  return (
    <section className="plate" aria-label="Send work to the agents">
      <div className="switch" role="group" aria-label="What to send">
        <button type="button" aria-pressed={tab === "pr"} onClick={() => setTab("pr")}>
          Pull request
        </button>
        <button type="button" aria-pressed={tab === "bug"} onClick={() => setTab("bug")}>
          Bug
        </button>
      </div>
      {tab === "pr" ? <PullRequestForm /> : <BugForm />}
    </section>
  );
}

function ServiceField() {
  return (
    <label>
      Service
      <select name="service">
        {SERVICES.map((s) => (
          <option key={s}>{s}</option>
        ))}
      </select>
    </label>
  );
}

function PullRequestForm() {
  const { call } = useSession();
  const { busy, error, run } = useAction();
  const [outcome, setOutcome] = useState<string>("port_conflict");
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void run(() => call("/sandbox/prs", Object.fromEntries(new FormData(event.currentTarget))));
      }}
    >
      <ServiceField />
      <label>
        Title
        <input name="title" required minLength={3} maxLength={120} defaultValue="Retry failed card payments" />
      </label>
      <label>
        When it is deployed, it
        <select name="outcome" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          {OUTCOMES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {outcome === "custom" && (
        <label>
          Deploy log
          <textarea name="log" required maxLength={8000} rows={6} placeholder="Paste the output of a failed deploy" aria-describedby="log-help" />
          <span className="hint" id="log-help">
            Remove passwords and keys first. The server also strips anything that looks like one. The log may be sent to
            an AI model.
          </span>
        </label>
      )}
      <button className="primary" disabled={busy}>
        Open pull request
      </button>
      {error && <p role="alert" className="problem">{error}</p>}
    </form>
  );
}

function BugForm() {
  const { call } = useSession();
  const { busy, error, run } = useAction();
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const { fault, ...bug } = Object.fromEntries(new FormData(event.currentTarget));
        void run(() => call("/sandbox/bugs", { ...bug, fault: fault || null }));
      }}
    >
      <ServiceField />
      <label>
        Severity
        <select name="severity" defaultValue="High">
          <option>Critical</option>
          <option>High</option>
          <option>Medium</option>
          <option>Low</option>
        </select>
      </label>
      <label>
        What is wrong
        <textarea name="description" required minLength={5} maxLength={500} rows={3} defaultValue="Checkout times out after 30 seconds for some customers." />
      </label>
      <label>
        What goes wrong along the way
        <select name="fault">
          {FAULTS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <button className="primary" disabled={busy}>
        Report bug
      </button>
      {error && <p role="alert" className="problem">{error}</p>}
    </form>
  );
}
