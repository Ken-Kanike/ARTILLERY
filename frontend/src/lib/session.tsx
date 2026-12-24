"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, request, type AiStatus, type SessionState } from "./api";

const STORAGE_KEY = "artilery-session";
const EMPTY: SessionState = { revision: -1, ai: { source: "rules", problem: null, can_add_key: false }, events: [], steps: [], artifacts: {} };
const BUSY_POLL = 700;
const QUIET_POLL = 5_000;
/** Stop asking for news when nobody has touched the page for this long. */
const IDLE_AFTER = 10 * 60_000;

type Status = "starting" | "ready" | "offline";

interface Session {
  status: Status;
  state: SessionState;
  /** Call the API as this visitor. */
  call: <T>(path: string, body?: unknown) => Promise<T>;
  /** Forget everything and begin with an empty sandbox. */
  restart: () => void;
}

const SessionContext = createContext<Session | null>(null);

const remember = (id: string | null) => {
  try {
    if (id) localStorage.setItem(STORAGE_KEY, id);
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Private browsing can refuse storage. The session then lasts until reload.
  }
};
const recall = () => {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
};

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<Status>("starting");
  const [state, setState] = useState<SessionState>(EMPTY);
  const id = useRef<string | null>(null);
  const starting = useRef<Promise<string> | null>(null);
  const lastTouch = useRef(0);
  const wake = useRef<() => void>(() => {});

  const ensure = useCallback(async () => {
    id.current ??= recall();
    if (id.current) return id.current;
    starting.current ??= request<{ session_id: string }>("/sandbox/session", { body: {} })
      .then(({ session_id }) => {
        id.current = session_id;
        remember(session_id);
        return session_id;
      })
      .finally(() => {
        starting.current = null;
      });
    return starting.current;
  }, []);

  const forget = useCallback(() => {
    id.current = null;
    remember(null);
    setState(EMPTY);
  }, []);

  const call = useCallback(
    async <T,>(path: string, body?: unknown): Promise<T> => {
      const send = async () => request<T>(path, { session: await ensure(), body });
      try {
        return await send();
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 401)) throw error;
        forget();
        return await send();
      } finally {
        lastTouch.current = Date.now();
        wake.current();
      }
    },
    [ensure, forget],
  );

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let revision = -1;
    let polledFor: string | null = null;
    let polling = false;
    let again = false;
    lastTouch.current = Date.now();

    const poll = async () => {
      if (polling) {
        again = true;
        return;
      }
      clearTimeout(timer);
      if (document.hidden || Date.now() - lastTouch.current > IDLE_AFTER) return;
      polling = true;
      again = false;
      let next = QUIET_POLL;
      try {
        const session = await ensure();
        if (session !== polledFor) revision = -1;
        polledFor = session;
        // The site and the API deploy separately, so an older API may not send `ai` yet.
        const fresh = await request<({ changed: true } & Omit<SessionState, "ai"> & { ai?: AiStatus }) | { changed: false; ai?: AiStatus }>(`/sandbox/state?revision=${revision}`, { session });
        if (stopped) return;
        setStatus("ready");
        if (id.current === session) {
          if (fresh.changed) {
            revision = fresh.revision;
            setState({ ...fresh, ai: fresh.ai ?? EMPTY.ai });
          } else {
            const ai = fresh.ai ?? EMPTY.ai;
            setState((now) => (JSON.stringify(now.ai) === JSON.stringify(ai) ? now : { ...now, ai }));
          }
        }
        if (fresh.changed || Date.now() - lastTouch.current < 15_000) next = BUSY_POLL;
      } catch (error) {
        if (stopped) return;
        if (error instanceof ApiError && error.status === 401) {
          forget();
          next = 0;
        } else {
          setStatus("offline");
        }
      } finally {
        polling = false;
        if (!stopped) timer = setTimeout(poll, again ? 0 : next);
      }
    };

    const touched = () => {
      const wasIdle = Date.now() - lastTouch.current > IDLE_AFTER;
      lastTouch.current = Math.max(lastTouch.current, Date.now() - 15_000);
      if (wasIdle) void poll();
    };
    wake.current = () => void poll();
    void poll();
    document.addEventListener("visibilitychange", wake.current);
    window.addEventListener("pointerdown", touched);
    window.addEventListener("keydown", touched);
    const visibility = wake.current;
    return () => {
      stopped = true;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pointerdown", touched);
      window.removeEventListener("keydown", touched);
    };
  }, [ensure, forget]);

  const restart = useCallback(() => {
    // Take the visitor's key off the server too, rather than waiting for it to expire.
    if (id.current) void request("/sandbox/ai-key/remove", { session: id.current, body: {} }).catch(() => {});
    forget();
    wake.current();
  }, [forget]);

  const value = useMemo(() => ({ status, state, call, restart }), [status, state, call, restart]);
  return <SessionContext value={value}>{children}</SessionContext>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession needs a SessionProvider");
  return session;
}
