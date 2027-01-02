/**
 * Building blocks of the Traverse Predictive Maintenance screens. Each one renders the
 * markup and classes defined in styles/tpm.css, so screens stay consistent with the design.
 */
import * as RadixDialog from "@radix-ui/react-dialog";
import * as Popover from "@radix-ui/react-popover";
import {
  useId,
  type ReactNode,
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { type Blocker, Link, NavigationType, useInRouterContext } from "react-router-dom";

import { openedFrom, returnFocus } from "../app/returnFocus";
import { leaves, useLeaveGuard } from "../app/useLeaveGuard";
import { BackLink } from "./BackLink";
import { settlingText } from "../app/words";
import { Icon } from "./icon";
import { ICONS } from "./icons";

import type { Band } from "./status";
import { bandTone } from "./tones";

export { Icon, ICONS };

export type ToneName = "danger" | "warning" | "info" | "success" | "unknown" | "neutral";

/** Status pill with a dot: bands, states, causes. */
export function Pill({
  tone,
  children,
  title,
  trunc,
}: {
  tone?: ToneName | null;
  children: ReactNode;
  title?: string;
  trunc?: boolean;
}) {
  return (
    <span
      className={`pill${tone && tone !== "neutral" ? ` p-${tone}` : ""}${trunc ? " trunc" : ""}`}
      title={title}
    >
      <span className="d" />
      {children}
    </span>
  );
}

/** Small square badge: priorities, counts, criticality, roles. */
export function Badge({ tone, children }: { tone?: ToneName | "ai" | null; children: ReactNode }) {
  return <span className={`bdg${tone && tone !== "neutral" ? ` b-${tone}` : ""}`}>{children}</span>;
}

/** `settlingUntil`: of a machine that is not scored because it was just started. */
export function BandPill({
  band,
  settlingUntil,
}: {
  band: Band | null | undefined;
  settlingUntil?: string | null;
}) {
  return (
    <Pill tone={bandTone(band)}>
      {band === "Unknown" && settlingUntil
        ? settlingText(settlingUntil)
        : (band ?? "Not monitored")}
    </Pill>
  );
}

/** Health bar with the number; hatched when there is no score, empty when not running. */
export function HealthBar({ health, band }: { health: number | null; band?: Band | null }) {
  const fill =
    health === null ? "unknown" : band === "Alert" ? "danger" : band === "Watch" ? "warning" : "";
  const width = band === "Not running" ? 0 : (health ?? 100);
  return (
    <span className="hb">
      <span className="tr">
        <span className={`fl ${fill}`} style={{ width: `${width}%` }} />
      </span>
      <span className="num" style={{ minWidth: 32, textAlign: "right" }}>
        {health === null ? "n/a" : Math.round(health)}
      </span>
    </span>
  );
}

/** Identifier that opens its record. */
export function RecordLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link className="idc" to={to}>
      {children}
    </Link>
  );
}

interface PageTab {
  value: string;
  label: string;
}

const PageTabsContext = createContext<{ title: string; strip: ReactNode } | null>(null);

/**
 * One menu entry with several pages on tabs. The page inside keeps its own explanation and
 * actions; its header shows the entry's title and, below it, the tabs.
 */
export function PageTabs({
  title,
  tabs,
  value,
  onChange,
  children,
}: {
  title: string;
  tabs: readonly PageTab[];
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  const strip = <Tabs label={title} value={value} tabs={tabs} onChange={onChange} />;
  return <PageTabsContext.Provider value={{ title, strip }}>{children}</PageTabsContext.Provider>;
}

/**
 * The top of every page. A page opened from another one has a single way back, the arrow beside
 * its title; where it sits in the plant is said in `sub`, as text. Pages of the menu have none.
 */
export function PageHeader({
  title,
  sub,
  parent,
  actions,
}: {
  title: ReactNode;
  sub?: ReactNode;
  /** The page above, for the back arrow of a page that is opened from another one. */
  parent?: { label: string; to: string };
  actions?: ReactNode;
}) {
  const tabs = useContext(PageTabsContext);
  // A record names its browser tab; a page of the menu has its title from the shell.
  const record = parent && !tabs && typeof title === "string" ? title : null;
  useEffect(() => {
    if (record) document.title = `${record} · Traverse PM`;
  }, [record]);
  return (
    <>
      <div className="phd">
        <div className="t">
          <div className="h">
            {parent && !tabs && <BackLink parent={parent} />}
            <h1>{tabs?.title ?? title}</h1>
          </div>
          {sub && <div className="sec s13">{sub}</div>}
        </div>
        {actions && <div className="acts">{actions}</div>}
      </div>
      {tabs?.strip}
    </>
  );
}

/** Explanation of a page behind one small button, for what the page cannot show by itself. */
export function HowTo({
  title,
  children,
  label = "How to read",
}: {
  title: string;
  children: ReactNode;
  label?: string;
}) {
  return (
    <Popover.Root>
      <Popover.Trigger className="iconbtn" aria-label={label} title={label}>
        <Icon d={ICONS.help} size={20} />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content className="tt" aria-label={title} align="end" sideOffset={4}>
          <b>{title}</b>
          <span>{children}</span>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

export function Panel({
  title,
  actions,
  children,
  className,
  id,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
}) {
  const own = useId();
  const heading = id ?? own;
  return (
    <section
      className={`pnl${className ? ` ${className}` : ""}`}
      aria-labelledby={title ? heading : undefined}
    >
      {(title || actions) && (
        <div className="pnlh">
          {title ? (
            <h2 className="pt" id={heading}>
              {title}
            </h2>
          ) : (
            <span />
          )}
          {actions && <div className="acts">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

export interface KpiItem {
  label: string;
  value: ReactNode;
  tone?: ToneName;
  to?: string;
  onClick?: () => void;
  pressed?: boolean;
}

export function Kpis({ items, cols, label }: { items: KpiItem[]; cols?: 3 | 4; label: string }) {
  return (
    <section className={`kpis${cols ? ` k${cols}` : ""}`} aria-label={label}>
      {items.map((k) => {
        const body = (
          <>
            <span className="kl">{k.label}</span>
            <span className="kv num">{k.value}</span>
          </>
        );
        const cls = `kpi${k.tone ? ` k-${k.tone}` : ""}`;
        if (k.to)
          return (
            <Link key={k.label} className={cls} to={k.to}>
              {body}
            </Link>
          );
        if (k.onClick)
          return (
            <button
              key={k.label}
              type="button"
              className={cls}
              aria-pressed={k.pressed}
              onClick={k.onClick}
              style={k.pressed ? { background: "var(--traverse-surface-selected)" } : undefined}
            >
              {body}
            </button>
          );
        return (
          <div key={k.label} className={cls}>
            {body}
          </div>
        );
      })}
    </section>
  );
}

/** Segmented control. */
export function Seg<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={o.value === value ? "on" : ""}
          aria-pressed={o.value === value}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Tabs<T extends string>({
  value,
  tabs,
  onChange,
  label,
  trailing,
}: {
  value: T;
  tabs: readonly { value: T; label: ReactNode }[];
  onChange: (value: T) => void;
  label: string;
  /** A control that governs what the tab shows, at the end of the row. */
  trailing?: ReactNode;
}) {
  const strip = (
    <div className="tabs" role="tablist" aria-label={label}>
      {tabs.map((t) => (
        <button
          key={t.value}
          type="button"
          role="tab"
          aria-selected={t.value === value}
          className={`tab${t.value === value ? " on" : ""}`}
          onClick={() => onChange(t.value)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
  if (!trailing) return strip;
  return (
    <div className="tabbar">
      {strip}
      <div className="acts">{trailing}</div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="empty">
      <span>{children}</span>
    </div>
  );
}

export function KeyValues({ rows, cols }: { rows: [ReactNode, ReactNode][]; cols?: 2 }) {
  return (
    <dl className={`kvs${cols ? " k2" : ""}`}>
      {rows.map(([k, v], i) => (
        <div key={i} style={{ display: "contents" }}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export interface StepItem {
  label: string;
  state: "done" | "on" | "todo";
  onClick?: () => void;
}

export function Steps({ steps, label }: { steps: StepItem[]; label: string }) {
  return (
    <nav className="steps" aria-label={label} style={{ ["--n" as string]: String(steps.length) }}>
      {steps.map((s, i) => (
        <button
          key={s.label}
          type="button"
          className={`stp${s.state === "on" ? " on" : s.state === "done" ? " done" : ""}`}
          aria-current={s.state === "on" ? "step" : undefined}
          disabled={!s.onClick}
          onClick={s.onClick}
        >
          <span className="n">{s.state === "done" ? "✓" : i + 1}</span>
          <span>{s.label}</span>
        </button>
      ))}
    </nav>
  );
}

const FIRST_FIELD =
  ".dlgb :is(input:not([type=hidden], [readonly]), select, textarea):not(:disabled)";

const focusOnShow = (button: HTMLButtonElement | null) => button?.focus();

/** Typed text, a date or a chosen file: what would have to be entered again. */
function isTyping(target: EventTarget): boolean {
  if (target instanceof HTMLTextAreaElement) return true;
  if (!(target instanceof HTMLInputElement)) return false;
  return !["checkbox", "radio", "search", "range"].includes(target.type);
}

/** The browser's back leaves the page under a dialog, and with it what was typed. */
function BackGuard({ onChange }: { onChange: (blocker: Blocker) => void }) {
  const blocker = useLeaveGuard((to) => to.historyAction === NavigationType.Pop && leaves(to));
  useEffect(() => onChange(blocker), [blocker, onChange]);
  return null;
}

/**
 * Modal dialog with the design's coloured title bar. Once something has been typed, Escape, a
 * click beside it, the cross and the browser's back ask before they close it; a Cancel button in
 * `footer` does not. `problems` stay in view above the footer, however long the form is.
 */
export function Dialog({
  open,
  onOpenChange,
  title,
  children,
  footer,
  wide,
  description,
  problems = [],
  onEdit,
  keepsTyping = true,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  description?: string;
  problems?: string[];
  /** An entry was changed: a refusal of the earlier one says nothing any more. */
  onEdit?: () => void;
  /** False once what was typed has been saved and the dialog only shows the result. */
  keepsTyping?: boolean;
}) {
  const [typed, setTyped] = useState(false);
  const opener = useRef<HTMLElement | null>(null);
  const [closing, setClosing] = useState(false);
  const [back, setBack] = useState<Blocker | null>(null);
  const routed = useInRouterContext();
  const guarded = typed && keepsTyping;
  const asking = guarded && (closing || back?.state === "blocked");
  const stay = () => {
    if (back?.state === "blocked") back.reset();
    setClosing(false);
  };
  const change = (next: boolean) => {
    if (next || !guarded) return onOpenChange(next);
    if (asking) stay();
    else setClosing(true);
  };
  const leave = () => {
    if (back?.state === "blocked") back.proceed();
    setTyped(false);
    setClosing(false);
    onOpenChange(false);
  };
  return (
    <RadixDialog.Root open={open} onOpenChange={change}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="scrim">
          <RadixDialog.Content
            className={`dlg${wide ? " wide" : ""}`}
            aria-describedby={description ? undefined : undefined}
            style={{ fontFamily: "var(--app-font)", fontSize: 14, lineHeight: 1.5 }}
            onOpenAutoFocus={(e) => {
              setTyped(false);
              setClosing(false);
              opener.current = openedFrom(document.activeElement);
              const first = (e.target as HTMLElement).querySelector<HTMLElement>(FIRST_FIELD);
              if (!first) return;
              e.preventDefault();
              first.focus();
            }}
            onCloseAutoFocus={(e) => {
              e.preventDefault();
              returnFocus(opener.current);
            }}
            onInput={(e) => {
              if (isTyping(e.target)) setTyped(true);
              onEdit?.();
            }}
          >
            <div className="dlgh">
              <RadixDialog.Title asChild>
                <h2>{title}</h2>
              </RadixDialog.Title>
              <RadixDialog.Close className="iconbtn" aria-label="Close">
                <Icon d={ICONS.close} size={20} />
              </RadixDialog.Close>
            </div>
            {description && (
              <RadixDialog.Description className="sr">{description}</RadixDialog.Description>
            )}
            {guarded && routed && <BackGuard onChange={setBack} />}
            <div className="dlgb">{children}</div>
            {problems.length > 0 && (
              <div className="dlgp">
                <Problems messages={problems} />
              </div>
            )}
            {asking ? (
              <div className="dlgf" role="alert">
                <b className="grow">Leave without saving?</b>
                <button className="btn btn-s" type="button" ref={focusOnShow} onClick={stay}>
                  Keep editing
                </button>
                <button className="btn btn-d" type="button" onClick={leave}>
                  Leave
                </button>
              </div>
            ) : (
              footer && <div className="dlgf">{footer}</div>
            )}
          </RadixDialog.Content>
        </RadixDialog.Overlay>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

/** Problems from the API, shown in place. */
export function Problems({ messages }: { messages: string[] }) {
  if (!messages.length) return null;
  return (
    <div
      className="notice"
      role="alert"
      style={{ borderLeftColor: "var(--traverse-status-danger-fg)" }}
    >
      {messages.map((m, i) => (
        <div key={i}>{m}</div>
      ))}
    </div>
  );
}

export function Loading({ what }: { what?: string }) {
  return <p className="sec s13">Loading{what ? ` ${what}` : ""}…</p>;
}
