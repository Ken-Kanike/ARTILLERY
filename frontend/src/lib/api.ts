/** Backend base URL. Set NEXT_PUBLIC_API_URL at build time when deploying. */
export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8001").replace(/\/+$/, "");

export type EventStatus = "queued" | "processing" | "done" | "dead" | "replayed";

export interface PipelineEvent {
  event_id: string;
  topic: string;
  key: string;
  payload: Record<string, unknown>;
  status: EventStatus;
  attempts: number;
  error: string | null;
  duration_ms: number | null;
  created_at: string;
}

export interface Step {
  id: number;
  event_id: string;
  agent: "triage" | "review" | "ops";
  name: string;
  status: "ok" | "error";
  detail: string;
  duration_ms: number;
  created_at: string;
}

export interface PullRequest {
  key: string;
  number: number;
  title: string;
  service: string;
  author: string;
  reviewer_name?: string;
  status: "opened" | "in_review" | "changes requested" | "approved" | "deployed" | "deploy failed";
}

export interface Diagnosis {
  root_cause: string;
  remediation: string;
  confidence: number;
  action_items: string[];
  engine: "ai" | "rules";
}

export interface Deployment {
  key: string;
  service: string;
  commit: string;
  pr_number?: number;
  status: "running" | "succeeded" | "failed" | "rolled back";
  log?: string;
  diagnosis?: Diagnosis;
}

export interface Ticket {
  key: string;
  summary: string;
  priority: string;
  status: string;
}

export interface Message {
  key: string;
  channel: string;
  text: string;
}

/** Whose key answers: the visitor's, the site's, or none at all. */
export interface AiStatus {
  source: "visitor" | "site" | "rules";
  /** What the visitor connected. It is not in use until they choose a model. */
  provider?: string | null;
  model?: string | null;
  problem: string | null;
  can_add_key: boolean;
}

/** What the Models page needs. The key itself never comes back from the server. */
export interface AiSetup {
  providers: { id: string; name: string; key_url: string | null }[];
  connected: { id: string; name: string; models: string[]; model: string | null } | null;
}

export interface SessionState {
  revision: number;
  ai: AiStatus;
  events: PipelineEvent[];
  steps: Step[];
  artifacts: {
    pr?: PullRequest[];
    deploy?: Deployment[];
    jira?: Ticket[];
    slack?: Message[];
    notion?: { key: string; title: string; status: string }[];
  };
}

export interface Stats {
  event_bus: "kafka" | "postgres";
  graph: "neo4j" | "memory";
  ai_model: string | null;
  own_keys: boolean;
  agents: Partial<Record<string, { processed: number; failed: number; average_ms: number }>>;
}

export interface Organization {
  services: { name: string; dependencies: string[]; oncall: string[]; teams: string[] }[];
  teams: { name: string; services: string[]; members: { name: string; skills: string[] }[] }[];
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export async function request<T>(path: string, options: { session?: string | null; body?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.session) headers["X-Session-Id"] = options.session;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(API_URL + path, {
    method: options.body === undefined ? "GET" : "POST",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: AbortSignal.timeout(90_000),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new ApiError(
      typeof detail === "string" ? detail : response.status === 422 ? "Check the form. Something is missing or too long." : "The server had a problem. Try again.",
      response.status,
    );
  }
  return data as T;
}
