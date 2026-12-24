"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useSession } from "@/lib/session";

const PAGES = [
  ["/", "Control room"],
  ["/events", "Event log"],
  ["/graph", "Organization"],
  ["/chatbot", "Ask"],
  ["/models", "Models"],
  ["/agents", "How it works"],
];

export function Header() {
  const pathname = usePathname();
  const { status, state, restart } = useSession();
  return (
    <>
      <header className="top">
        <Link href="/" className="name">
          Artilery
        </Link>
        <nav aria-label="Pages">
          {PAGES.map(([href, label]) => (
            <Link key={href} href={href} aria-current={pathname === href ? "page" : undefined}>
              {label}
            </Link>
          ))}
        </nav>
        {state.events.length > 0 && (
          <button type="button" className="reset" onClick={restart}>
            Start over
          </button>
        )}
      </header>
      {status !== "ready" && (
        <p className="notice" role="status">
          {status === "starting"
            ? "Connecting. The server sleeps when nobody is here, so the first visit can take a minute."
            : "The server is not answering. Trying again every few seconds."}
        </p>
      )}
    </>
  );
}
