"use client";

import type { PipelineEvent, PullRequest, Step } from "@/lib/api";

type Signal = "off" | "active" | "clear" | "waiting" | "stopped";

interface Station {
  id: string;
  label: string;
  wide: [number, number];
  tall: [number, number];
}

const STATIONS: Station[] = [
  { id: "bug", label: "Bug reported", wide: [90, 62], tall: [46, 50] },
  { id: "owner", label: "Owner found", wide: [300, 62], tall: [46, 130] },
  { id: "ticket", label: "Ticket opened", wide: [510, 62], tall: [46, 210] },
  { id: "told", label: "On-call told", wide: [720, 62], tall: [46, 290] },
  { id: "pr", label: "Pull request", wide: [90, 182], tall: [196, 50] },
  { id: "reviewer", label: "Reviewer assigned", wide: [300, 182], tall: [196, 130] },
  { id: "approval", label: "Your approval", wide: [510, 182], tall: [196, 210] },
  { id: "deploy", label: "Deploy", wide: [720, 182], tall: [196, 290] },
  { id: "live", label: "Live", wide: [930, 182], tall: [196, 450] },
  { id: "diagnosis", label: "Diagnosis", wide: [840, 282], tall: [250, 350] },
  { id: "rollback", label: "Rolled back", wide: [980, 282], tall: [250, 410] },
];

const SECTIONS: [string, string][] = [
  ["bug", "owner"],
  ["owner", "ticket"],
  ["ticket", "told"],
  ["pr", "reviewer"],
  ["reviewer", "approval"],
  ["approval", "deploy"],
  ["deploy", "live"],
  ["deploy", "diagnosis"],
  ["diagnosis", "rollback"],
];

const SPOKEN: Record<Signal, string> = {
  off: "not reached",
  active: "in progress",
  clear: "done",
  waiting: "waiting for you",
  stopped: "problem",
};

/** Works out each signal from the newest bug and the newest pull request. */
export function readSignals(events: PipelineEvent[], steps: Step[], prs: PullRequest[]): Record<string, Signal> {
  const signals: Record<string, Signal> = Object.fromEntries(STATIONS.map((s) => [s.id, "off"]));

  const bug = events.find((e) => e.topic === "bug.ingested");
  if (bug) {
    const own = steps.filter((s) => s.event_id === bug.event_id);
    const passed = (name: string) => own.some((s) => s.name === name && s.status === "ok");
    signals.bug = "clear";
    const order: [string, string][] = [
      ["owner", "query_owner"],
      ["ticket", "create_jira"],
      ["told", "notify_slack"],
    ];
    const next = order.find(([, step]) => !passed(step));
    for (const [station, step] of order) if (passed(step)) signals[station] = "clear";
    if (next) signals[next[0]] = bug.status === "dead" || own[0]?.status === "error" ? "stopped" : "active";
  }

  const pr = prs[0];
  if (pr) {
    const topicOf = new Map(events.filter((e) => e.key === String(pr.number)).map((e) => [e.event_id, e.topic]));
    // Newest first. Steps from before the latest deploy attempt no longer count.
    const own = steps.filter((s) => topicOf.has(s.event_id));
    const lastDeploy = own.find((s) => s.name === "trigger_deploy");
    const passed = (name: string, after?: Step) =>
      own.find((s) => s.name === name && s.status === "ok" && (!after || s.id > after.id));

    signals.pr = "clear";
    const reviewed = passed("save_state");
    signals.reviewer = reviewed ? "clear" : "active";
    const approved = passed("handle_approval");
    if (reviewed) signals.approval = approved ? "clear" : "waiting";
    if (approved) {
      const redeploying = !lastDeploy || approved.id > lastDeploy.id;
      const failed = !redeploying && passed("diagnose", lastDeploy);
      const live = !redeploying && passed("resolve", lastDeploy);
      signals.deploy = failed ? "stopped" : live ? "clear" : "active";
      if (live) signals.live = "clear";
      if (failed) {
        signals.diagnosis = "clear";
        const told = passed("notify_failure", lastDeploy);
        signals.rollback = !told ? "active" : told.detail.includes("Rolled back") ? "clear" : "waiting";
      }
    }
  }
  return signals;
}

function Diagram({ signals, tall }: { signals: Record<string, Signal>; tall: boolean }) {
  const at = (id: string) => STATIONS.find((s) => s.id === id)![tall ? "tall" : "wide"];
  return (
    <svg viewBox={tall ? "0 0 360 490" : "0 0 1040 330"} className={tall ? "track track-tall" : "track track-wide"} role="img" aria-label={describe(signals)}>
      {/* Lit sections last, so an unused branch never covers them. */}
      {SECTIONS.toSorted((a, b) => Number(signals[a[1]] !== "off") - Number(signals[b[1]] !== "off")).map(([from, to]) => {
        const [x1, y1] = at(from);
        const [x2, y2] = at(to);
        const lit = signals[to] !== "off";
        const bend = from === "deploy" && to === "diagnosis";
        const path = bend
          ? tall
            ? `M${x1} ${y1} V${y1 + 22} L${x2} ${y1 + 48} V${y2}`
            : `M${x1} ${y1} H${x1 + 48} L${x2 - 34} ${y2} H${x2}`
          : `M${x1} ${y1} L${x2} ${y2}`;
        return <path key={from + to} d={path} className={lit ? "rail rail-lit" : "rail"} />;
      })}
      {STATIONS.map((station) => {
        const [x, y] = at(station.id);
        const signal = signals[station.id];
        return (
          <g key={station.id} transform={`translate(${x} ${y})`} className={`signal signal-${signal}`}>
            <circle r={15} className="signal-ring" />
            <circle r={8} className="signal-lamp" />
            <text x={tall ? 24 : 0} y={tall ? 5 : 38} textAnchor={tall ? "start" : "middle"}>
              {tall ? <Wrapped text={station.label} /> : station.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function Wrapped({ text }: { text: string }) {
  const words = text.split(" ");
  if (words.length === 1) return text;
  return (
    <>
      <tspan x={24} dy="-0.45em">{words[0]}</tspan>
      <tspan x={24} dy="1.1em">{words.slice(1).join(" ")}</tspan>
    </>
  );
}

const describe = (signals: Record<string, Signal>) =>
  STATIONS.map((s) => `${s.label}: ${SPOKEN[signals[s.id]]}`).join(". ");

export function Track({ signals }: { signals: Record<string, Signal> }) {
  return (
    <>
      <Diagram signals={signals} tall={false} />
      <Diagram signals={signals} tall />
    </>
  );
}
