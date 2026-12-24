"use client";

import Link from "next/link";
import type { Stats } from "@/lib/api";
import { useFetched } from "@/lib/use-fetched";

const AGENTS = [
  {
    id: "triage",
    name: "Triage",
    listens: "bug.ingested",
    does: "Finds who is on call, opens a ticket, copies it to Notion and messages the owner. If one service is down it retries, and it never opens a second ticket for the same bug.",
  },
  {
    id: "review",
    name: "Review",
    listens: "pr.opened, pr.reviewed, pr.approved",
    does: "Picks a reviewer by matching skills to the changed files and skipping people who are busy on call. After approval it asks for a deploy, once per commit.",
  },
  {
    id: "ops",
    name: "Ops",
    listens: "deploy.triggered, deploy.failed, deploy.succeeded",
    does: "Reads the log of a failed deploy and works out the cause. At 80% confidence or more it rolls back on its own. After three failures in a row it escalates.",
  },
];

export default function HowItWorks() {
  const { data: stats, failed } = useFetched<Stats>("/stats");
  const bus = stats?.event_bus === "kafka" ? "Kafka" : "a Postgres queue";
  return (
    <>
      <div className="intro">
        <h1>How it works</h1>
        <p>
          Nothing calls an agent directly. Each one waits for events, does its job and publishes what happened, and that
          sets off the next one.
        </p>
      </div>
      <div className="agents">
        {AGENTS.map((agent) => {
          const numbers = stats?.agents[agent.id];
          return (
            <section key={agent.id}>
              <h2>{agent.name}</h2>
              <p>{agent.does}</p>
              <dl>
                <dt>Listens for</dt>
                <dd>{agent.listens}</dd>
                <dt>Events handled</dt>
                <dd>{failed ? "Not available" : stats ? (numbers?.processed ?? 0).toLocaleString() : "Loading"}</dd>
                <dt>Sent to dead letters</dt>
                <dd>{failed ? "Not available" : stats ? (numbers?.failed ?? 0).toLocaleString() : "Loading"}</dd>
                <dt>Average time</dt>
                <dd>{numbers ? `${numbers.average_ms} ms` : "None yet"}</dd>
              </dl>
            </section>
          );
        })}
      </div>
      <div className="prose-page">
        {stats && (
          <>
            <h2>What this server runs on</h2>
            <p>
              Events travel through {bus}. The organization lives in {stats.graph === "neo4j" ? "Neo4j" : "memory"}.{" "}
              {stats.ai_model
                ? `Failed deploys and questions go to ${stats.ai_model}. When its daily budget runs out, known failure patterns take over.`
                : "Without an AI model, failed deploys are matched against known failure patterns."}{" "}
              {stats.own_keys && (
                <>
                  <Link href="/models">Add your own key</Link> to use Gemini, OpenAI, Groq, Grok, Claude and others.
                </>
              )}
            </p>
          </>
        )}
        <h2>What is simulated</h2>
        <p>
          Jira, Notion, Slack and the deploy target. The agents call them through the same code they would use for the real
          ones, and the results are kept in your sandbox.
        </p>
        <h2>What is kept</h2>
        <p>
          Your sandbox is private to this browser and expires after 24 hours. Things that look like passwords, keys or email
          addresses are removed from what you type. If you add an API key, it stays in the server&apos;s memory for this
          sandbox only and is dropped after an hour without use. It is never written to the database or the logs.
        </p>
        <h2>Run it on your own repository</h2>
        <p>
          The agents also accept signed GitHub webhooks and can use real Jira, Notion, Slack and AWS accounts. The{" "}
          <a href="https://github.com/Ken-Kanike/ARTILLERY">source code</a> explains how to host it yourself.
        </p>
      </div>
    </>
  );
}
