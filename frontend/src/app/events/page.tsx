"use client";

import { Fragment, useState } from "react";
import { ReplayButton } from "@/components/results";
import type { EventStatus } from "@/lib/api";
import { useSession } from "@/lib/session";

const LABELS: Record<EventStatus, string> = {
  queued: "Waiting",
  processing: "Being handled",
  done: "Handled",
  dead: "Dead letter",
  replayed: "Replayed",
};

export default function EventLog() {
  const { events } = useSession().state;
  const [onlyDead, setOnlyDead] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const shown = onlyDead ? events.filter((e) => e.status === "dead") : events;

  return (
    <>
      <div className="intro">
        <h1>Event log</h1>
        <p>
          Every message that passed through the queue in your sandbox, newest first. An event that keeps failing is
          parked as a dead letter, so nothing is lost and it can be replayed.
        </p>
      </div>
      <label className="check">
        <input type="checkbox" checked={onlyDead} onChange={(e) => setOnlyDead(e.target.checked)} />
        Only dead letters
      </label>
      {shown.length === 0 ? (
        <p className="empty">
          {onlyDead ? "No dead letters. Report a bug with “Jira is down” to make one." : "No events yet. Send something from the control room."}
        </p>
      ) : (
        <div className="scroller" tabIndex={0} role="region" aria-label="Events">
          <table>
            <thead>
              <tr>
                <th>Topic</th>
                <th>Key</th>
                <th>Status</th>
                <th>Tries</th>
                <th>Time taken</th>
                <th>Sent</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {shown.map((e) => (
                <Fragment key={e.event_id}>
                  <tr>
                    <td>{e.topic}</td>
                    <td>{e.key}</td>
                    <td>
                      <span className={`state state-${e.status}`}>{LABELS[e.status]}</span>
                    </td>
                    <td>{e.attempts || ""}</td>
                    <td>{e.duration_ms === null ? "" : `${e.duration_ms} ms`}</td>
                    <td>{new Date(e.created_at).toLocaleTimeString()}</td>
                    <td>
                      <button type="button" aria-expanded={open === e.event_id} onClick={() => setOpen(open === e.event_id ? null : e.event_id)}>
                        {open === e.event_id ? "Hide" : "Show"} contents
                      </button>
                    </td>
                  </tr>
                  {(open === e.event_id || e.status === "dead") && (
                    <tr className="extra">
                      <td colSpan={7}>
                        {e.error && <p className="problem">{e.error}</p>}
                        {e.status === "dead" && <ReplayButton event={e} />}
                        {open === e.event_id && <pre>{JSON.stringify(e.payload, null, 2)}</pre>}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
