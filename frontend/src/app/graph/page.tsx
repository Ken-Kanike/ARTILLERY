"use client";

import { useState } from "react";
import type { Organization } from "@/lib/api";
import { useFetched } from "@/lib/use-fetched";

const PLACES: Record<string, [number, number]> = {
  APIGateway: [120, 150],
  PaymentService: [400, 60],
  AuthService: [680, 60],
  UserService: [400, 240],
  NotificationService: [680, 240],
};
const [W, H] = [190, 52];

export default function OrganizationPage() {
  const { data, failed } = useFetched<Organization>("/graph");
  const [picked, setPicked] = useState("PaymentService");
  const service = data?.services.find((s) => s.name === picked);
  const usedBy = data?.services.filter((s) => s.dependencies.includes(picked)).map((s) => s.name) ?? [];
  const team = data?.teams.find((t) => service?.teams.includes(t.name));

  return (
    <>
      <div className="intro">
        <h1>Organization</h1>
        <p>
          The agents look here to find who owns a service, who is on call and who should review a change. This is a made-up
          company.
        </p>
      </div>
      {failed && <p className="problem">The organization could not be loaded. Reload the page to try again.</p>}
      {data && (
        <div className="map">
          <svg viewBox="0 0 800 310" role="group" aria-label="Services and what they depend on">
            <defs>
              <marker id="tip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="4" markerHeight="4" orient="auto">
                <path d="M0 0 L10 5 L0 10 Z" />
              </marker>
            </defs>
            {data.services.flatMap((s) =>
              s.dependencies.map((d) => {
                if (!PLACES[s.name] || !PLACES[d]) return null;
                const [a, b] = [edge(PLACES[s.name], PLACES[d]), edge(PLACES[d], PLACES[s.name])];
                const lit = s.name === picked || d === picked;
                return <path key={s.name + d} d={`M${a[0]} ${a[1]} L${b[0]} ${b[1]}`} className={lit ? "link link-lit" : "link"} markerEnd="url(#tip)" />;
              }),
            )}
            {data.services.map((s) => {
              const [x, y] = PLACES[s.name] ?? [0, 0];
              return (
                <g
                  key={s.name}
                  role="button"
                  tabIndex={0}
                  aria-pressed={s.name === picked}
                  className="node"
                  transform={`translate(${x - W / 2} ${y - H / 2})`}
                  onClick={() => setPicked(s.name)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setPicked(s.name);
                    }
                  }}
                >
                  <rect width={W} height={H} />
                  <text x={W / 2} y={H / 2 + 6} textAnchor="middle">
                    {s.name}
                  </text>
                </g>
              );
            })}
          </svg>
          {service && (
            <aside aria-live="polite">
              <h2>{service.name}</h2>
              <dl>
                <dt>On call this week</dt>
                <dd>{service.oncall.join(", ") || "Nobody"}</dd>
                <dt>Depends on</dt>
                <dd>{service.dependencies.join(", ") || "Nothing"}</dd>
                <dt>Used by</dt>
                <dd>{usedBy.join(", ") || "Nothing"}</dd>
              </dl>
              {team && (
                <>
                  <h3>Owned by {team.name}</h3>
                  <ul className="rows">
                    {team.members.map((m) => (
                      <li key={m.name}>
                        <strong>{m.name}</strong>
                        <span className="quiet">{m.skills.join(", ")}</span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </aside>
          )}
        </div>
      )}
    </>
  );
}

/** Where the line from one box to another leaves the first box. */
function edge([x, y]: [number, number], [tx, ty]: [number, number]): [number, number] {
  const [dx, dy] = [tx - x, ty - y];
  const scale = Math.min(dx ? (W / 2 + 3) / Math.abs(dx) : Infinity, dy ? (H / 2 + 3) / Math.abs(dy) : Infinity);
  return [x + dx * scale, y + dy * scale];
}
