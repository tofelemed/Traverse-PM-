import * as Dialog from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { fetchFleetKpis } from "../api/fleet";
import { menuFor } from "../app/screens";
import { useScope } from "../app/scope";
import { useMe } from "../app/session";
import { findScreen } from "../app/useScreen";
import { Icon } from "../components/ui";

const COLLAPSE_KEY = "pmp.sidebar";

function sum(record: Record<string, number> | undefined): number {
  return Object.values(record ?? {}).reduce((a, b) => a + b, 0);
}

function MenuLinks({
  collapsed = false,
  onChoose,
}: {
  collapsed?: boolean;
  onChoose?: () => void;
}) {
  const location = useLocation();
  const me = useMe().data;
  const active = findScreen(location.pathname)?.nav;
  const place = useScope().node?.code; // the figures are those of the pages behind the links
  const kpis = useQuery({
    queryKey: ["fleet", "kpis", ...(place ? [place] : [])],
    queryFn: ({ signal }) => fetchFleetKpis(signal, place),
  });
  const counts: Partial<Record<string, number>> = {
    al: sum(kpis.data?.open_alerts),
    ca: kpis.data?.open_cases ?? 0,
  };

  return (
    <>
      {menuFor(me).map((group) => (
        <div key={group.label} style={{ display: "contents" }}>
          <div className="sbg">{group.label}</div>
          {group.links.map((link) => {
            const on = link.key === active;
            const count = counts[link.key];
            return (
              <Link
                key={link.key}
                className={`sbi${on ? " on" : ""}`}
                to={link.to}
                onClick={onChoose}
                aria-current={on ? "page" : undefined}
                title={collapsed ? link.label : undefined}
              >
                <Icon d={link.icon} />
                <span className="sbl">{link.label}</span>
                {count ? <span className="bdg cnt">{count}</span> : null}
              </Link>
            );
          })}
        </div>
      ))}
    </>
  );
}

export function Sidebar() {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(COLLAPSE_KEY) === "1";
    } catch {
      return false;
    }
  });
  function toggle() {
    const next = !collapsed;
    setCollapsed(next);
    try {
      localStorage.setItem(COLLAPSE_KEY, next ? "1" : "0");
    } catch {
      // storage blocked
    }
  }

  return (
    <nav className={`sb${collapsed ? " sb-collapsed" : ""}`} aria-label="Predictive Maintenance">
      <MenuLinks collapsed={collapsed} />
      <div className="sbfoot">
        <button className="sbi" type="button" onClick={toggle} aria-expanded={!collapsed}>
          <Icon d={collapsed ? "M9 6l6 6-6 6" : "M15 6l-6 6 6 6"} />
          <span className="sbl">{collapsed ? "Expand" : "Collapse"}</span>
        </button>
      </div>
    </nav>
  );
}

/** On a narrow screen the menu opens over the page and closes once a page is chosen. */
export function MenuButton() {
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="iconbtn" aria-label="Menu">
        <Icon d="M4 7h16M4 12h16M4 17h16" size={20} />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="menu-shade" />
        <Dialog.Content className="app sb sb-drawer" aria-describedby={undefined}>
          <Dialog.Title className="sr">Menu</Dialog.Title>
          <nav aria-label="Predictive Maintenance">
            <MenuLinks onChoose={() => setOpen(false)} />
          </nav>
          <Dialog.Close className="btn btn-s">Close menu</Dialog.Close>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
