import { useEffect, useLayoutEffect } from "react";
import { Outlet, useLocation } from "react-router-dom";

import { Announcer } from "../app/Announcer";
import { LiveEvents } from "../app/LiveEvents";
import { ScopeProvider } from "../app/ScopeProvider";
import { rememberVisit } from "../app/lastVisit";
import { useNarrow } from "../app/useNarrow";
import { useScreen } from "../app/useScreen";
import { ConnectionNotice } from "./ConnectionNotice";
import { Header } from "./Header";
import { SessionEnded } from "./SessionEnded";
import { Sidebar } from "./Sidebar";

export function AppShell() {
  const screen = useScreen();
  const narrow = useNarrow();
  const { pathname, search } = useLocation();
  useEffect(() => rememberVisit(pathname, search), [pathname, search]);
  // Before the effects of the page, which puts the name of a record here (PageHeader).
  useLayoutEffect(() => {
    document.title = screen ? `${screen.title} · Traverse PM` : "Traverse PM";
  }, [screen]);
  // The second press of a double-click would send a form twice.
  useEffect(() => {
    const once = (e: MouseEvent) => {
      if (e.detail > 1 && e.target instanceof Element && e.target.closest(".btn-p, .btn-d")) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    document.addEventListener("click", once, true);
    return () => document.removeEventListener("click", once, true);
  }, []);
  return (
    <Announcer>
      <LiveEvents>
        <ScopeProvider>
          <div className="app">
            <a href="#main" className="skip-link">
              Skip to content
            </a>
            <Header />
            <div className="shell">
              {!narrow && <Sidebar />}
              <main id="main" tabIndex={-1} className="pg">
                <ConnectionNotice />
                <Outlet />
              </main>
            </div>
          </div>
          <SessionEnded />
        </ScopeProvider>
      </LiveEvents>
    </Announcer>
  );
}
