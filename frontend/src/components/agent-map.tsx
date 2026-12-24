"use client";

import type { PipelineEvent, PullRequest, Step } from "@/lib/api";

type AgentId = "triage" | "review" | "ops" | "chatbot";
type Status = "idle" | "working" | "retrying" | "stuck" | "waiting";

interface Agent {
  id: AgentId;
  name: string;
  wide: [number, number];
  tall: [number, number];
}

const AGENTS: Agent[] = [
  { id: "triage", name: "Triage", wide: [2, 66], tall: [4, 4] },
  { id: "review", name: "Review", wide: [180, 66], tall: [226, 4] },
  { id: "ops", name: "Ops", wide: [358, 66], tall: [4, 182] },
  { id: "chatbot", name: "Chatbot", wide: [536, 66], tall: [226, 182] },
];
const HEIGHT = 64;
/** The queue: a bar above the agents on wide screens, and a box between them on narrow ones. */
const QUEUE = { wide: { x: 2, y: 2, width: 684, height: 36 }, tall: { x: 122, y: 106, width: 136, height: 38 } };

const HANDLES: Record<string, AgentId> = {
  "bug.ingested": "triage",
  "pr.opened": "review",
  "pr.reviewed": "review",
  "pr.approved": "review",
  "deploy.triggered": "ops",
  "deploy.failed": "ops",
  "deploy.succeeded": "ops",
};

const WORDS: Record<Status, string> = {
  idle: "Idle",
  working: "Working",
  retrying: "Retrying",
  stuck: "Needs help",
  waiting: "Waiting for you",
};
/** The lamp colours are the ones the track uses. */
const LAMP: Record<Status, string> = {
  idle: "off",
  working: "active",
  retrying: "retrying",
  stuck: "stopped",
  waiting: "waiting",
};

interface Props {
  events: PipelineEvent[];
  /** Newest first, and only those already shown on the page. */
  steps: Step[];
  prs?: PullRequest[];
  /** Steps are shown one by one. This is the agent of the next one, if there are more to show. */
  acting?: string;
  asking?: boolean;
}

function statusOf(agent: AgentId, { events, steps, prs = [], acting, asking }: Props): Status {
  if (agent === "chatbot") return asking ? "working" : "idle";
  const own = events.filter((e) => HANDLES[e.topic] === agent);
  const busy = acting ? acting === agent : own.some((e) => e.status === "queued" || e.status === "processing");
  if (busy) return steps.find((s) => s.agent === agent)?.status === "error" ? "retrying" : "working";
  if (acting) return "idle";
  if (own.some((e) => e.status === "dead")) return "stuck";
  if (agent === "review" && prs.some((pr) => pr.status === "in_review" || pr.status === "changes requested")) return "waiting";
  return "idle";
}

function Diagram({ layout, status, waiting }: { layout: "wide" | "tall"; status: Record<AgentId, Status>; waiting: number }) {
  const wide = layout === "wide";
  const queue = QUEUE[layout];
  const middle = [queue.x + queue.width / 2, queue.y + queue.height / 2];
  const width = 150;
  return (
    <svg viewBox={wide ? "0 0 688 132" : "0 0 380 250"} className={`map-${layout}`} aria-hidden="true">
      {AGENTS.map((agent) => {
        const [x, y] = agent[layout];
        const end = wide ? `V${middle[1]}` : `L${middle[0]} ${middle[1]}`;
        return (
          <path
            key={agent.id}
            d={`M${x + width / 2} ${y + HEIGHT / 2} ${end}`}
            className={["working", "retrying"].includes(status[agent.id]) ? "wire wire-lit" : "wire"}
            strokeDasharray={agent.id === "chatbot" ? "3 6" : undefined}
          />
        );
      })}
      <g className="hub">
        <rect {...queue} />
        <text x={middle[0]} y={middle[1] + 6} textAnchor="middle">
          {waiting ? `Queue: ${waiting}` : "Queue empty"}
        </text>
      </g>
      {AGENTS.map((agent) => (
        <g key={agent.id} transform={`translate(${agent[layout].join(" ")})`} className={`agent signal signal-${LAMP[status[agent.id]]}`}>
          <rect width={width} height={HEIGHT} />
          <circle cx={22} cy={25} r={7} className="signal-lamp" />
          <text x={38} y={31} className="agent-name">
            {agent.name}
          </text>
          <text x={38} y={51}>
            {WORDS[status[agent.id]]}
          </text>
        </g>
      ))}
    </svg>
  );
}

/** The four agents, the queue that connects them, and what each is doing now. */
export function AgentMap(props: Props) {
  const status = Object.fromEntries(AGENTS.map(({ id }) => [id, statusOf(id, props)])) as Record<AgentId, Status>;
  const waiting = props.events.filter((e) => e.status === "queued" || e.status === "processing").length;
  const spoken = AGENTS.map(({ id, name }) => `${name}: ${WORDS[status[id]]}`).join(". ");

  return (
    <section className="agent-map">
      <h2>Agents</h2>
      <div role="img" aria-label={`${spoken}. Events in the queue: ${waiting}.`}>
        <Diagram layout="wide" status={status} waiting={waiting} />
        <Diagram layout="tall" status={status} waiting={waiting} />
      </div>
      <p className="hint">Triage, Review and Ops work from the queue. Chatbot only reads what they did.</p>
    </section>
  );
}
