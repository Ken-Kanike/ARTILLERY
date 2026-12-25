import type { Metadata } from "next";
import "@fontsource-variable/overpass";
import "@fontsource/overpass-mono";
import "./globals.css";
import { Header } from "@/components/header";
import { SessionProvider } from "@/lib/session";

export const metadata: Metadata = {
  title: "Artilery: agents that triage, review and deploy",
  description: "Break a deploy and watch event-driven agents diagnose it, roll it back and tell the right people.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <SessionProvider>
          <Header />
          <main>{children}</main>
          <footer className="site-footer">
            <div>
              <p>© 2026 Junaid Shaikh</p>
              <p>
                <a href="https://github.com/Ken-Kanike">GitHub</a>
                <a href="https://github.com/Ken-Kanike/ARTILLERY">Source code</a>
              </p>
            </div>
          </footer>
        </SessionProvider>
      </body>
    </html>
  );
}
