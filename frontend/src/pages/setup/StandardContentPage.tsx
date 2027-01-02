import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState } from "react";

import { errorMessages } from "../../api/client";
import { type ContentItem, decideStandardContent } from "../../api/standardContent";
import { useAnnounce } from "../../app/liveContext";
import { sentence } from "../../app/sentence";
import { Dialog, Empty, HowTo, PageHeader, Panel, Pill, Problems } from "../../components/ui";
import { unread } from "../../components/unread";
import { useStandardContent, waitingContent } from "./standardContentModel";
import { type Compared, compare, modeLines, templateLines } from "./compareContent";
import { useTypes } from "./setupModel";
import { useTypeName } from "./typeName";

const KIND = { failure_mode: "Failure mode", template: "Model template" } as const;

const STATE = {
  new: { label: "New", tone: "info", text: "Not in this installation yet." },
  update: { label: "Update", tone: "info", text: "The standard changed. Your copy did not." },
  changed: { label: "Differs", tone: "warning", text: "Your version differs from the standard." },
  own: { label: "Your version kept", tone: "neutral", text: "" },
  current: { label: "Standard", tone: "success", text: "" },
} as const;

const keyOf = (i: ContentItem) => `${i.kind}:${i.asset_type}:${i.code}`;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The failure modes and templates of the installed release: take them over or keep one's own. */
export function StandardContentPage() {
  const content = useStandardContent();
  const client = useQueryClient();
  const announce = useAnnounce();
  const [replacing, setReplacing] = useState<ContentItem | null>(null);
  const decide = useMutation({
    mutationFn: (d: { decision: "take_over" | "keep_own"; items: ContentItem[] }) =>
      decideStandardContent(d.decision, d.items),
    onSuccess: async (listed, d) => {
      client.setQueryData(["standard-content"], listed);
      announce(
        d.decision === "take_over"
          ? `${plural(d.items.length, "standard item")} taken over`
          : `Your version of ${d.items[0]!.name} is kept`,
      );
      setReplacing(null);
      await Promise.all(
        [["library"], ["templates"], ["model-templates"]].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      );
    },
  });
  const items = content.data?.items ?? [];
  const waiting = waitingContent(items);
  const untouched = waiting.filter((i) => i.state !== "changed");
  const rest = items.filter((i) => !waiting.includes(i));

  return (
    <>
      <PageHeader
        title="Standard content"
        actions={
          <HowTo title="How standard content works">
            Each release brings standard failure modes and model templates. Yours do not change
            until a model engineer takes one over. Existing models are not affected.
          </HowTo>
        }
      />
      <Panel
        title={`To decide${content.data ? `, release ${content.data.release}` : ""} (${waiting.length})`}
        actions={
          untouched.length > 1 && (
            <button
              className="btn btn-p"
              type="button"
              disabled={decide.isPending}
              onClick={() => decide.mutate({ decision: "take_over", items: untouched })}
            >
              Take over all new and updated ({untouched.length})
            </button>
          )
        }
      >
        <Problems messages={decide.isError ? errorMessages(decide.error) : []} />
        {!content.data ? (
          unread([content], 3)
        ) : waiting.length === 0 ? (
          <Empty>Nothing to decide.</Empty>
        ) : (
          <ContentTable
            items={waiting}
            actions={(i) => (
              <>
                <button
                  className="btn btn-s"
                  type="button"
                  aria-label={`Take over ${i.name}, ${i.asset_type}`}
                  disabled={decide.isPending}
                  onClick={() =>
                    i.state === "changed"
                      ? setReplacing(i)
                      : decide.mutate({ decision: "take_over", items: [i] })
                  }
                >
                  Take over
                </button>
                <button
                  className="btn btn-s"
                  type="button"
                  aria-label={`${i.state === "new" ? "Leave out" : "Keep our version of"} ${i.name}, ${i.asset_type}`}
                  disabled={decide.isPending}
                  onClick={() => decide.mutate({ decision: "keep_own", items: [i] })}
                >
                  {i.state === "new" ? "Leave out" : "Keep ours"}
                </button>
              </>
            )}
          />
        )}
      </Panel>
      {rest.length > 0 && (
        <Panel title={`Decided (${rest.length})`}>
          <ContentTable
            items={rest}
            actions={(i) =>
              i.state === "own" && (
                <button
                  className="btn btn-s"
                  type="button"
                  aria-label={`Take over ${i.name}, ${i.asset_type}`}
                  disabled={decide.isPending}
                  onClick={() => setReplacing(i)}
                >
                  Take over
                </button>
              )
            }
          />
        </Panel>
      )}
      {replacing && (
        <Dialog
          open
          wide
          onOpenChange={(o) => !o && setReplacing(null)}
          title={`Take over the standard ${replacing.name}?`}
          footer={
            <>
              <button className="btn btn-s" type="button" onClick={() => setReplacing(null)}>
                Cancel
              </button>
              <button
                className="btn btn-p"
                type="button"
                disabled={decide.isPending}
                onClick={() => decide.mutate({ decision: "take_over", items: [replacing] })}
              >
                Take over
              </button>
            </>
          }
        >
          <p className="s13">
            {replacing.kind === "template"
              ? "The standard replaces your template. The audit log keeps yours."
              : "The standard is used from the next diagnosis. Your version stays in the history."}
          </p>
          <Comparison item={replacing} />
        </Dialog>
      )}
    </>
  );
}

/** The plant's version beside the standard, with what taking the standard over changes marked. */
function Comparison({ item }: { item: ContentItem }) {
  const types = useTypes();
  const roles = types.data?.find((t) => t.code === item.asset_type)?.roles;
  const role = (code: string) => roles?.find((r) => r.code === code)?.name ?? sentence(code);
  const [ours, standard] =
    item.kind === "failure_mode"
      ? [item.plant && modeLines(item.plant, role), modeLines(item.standard, role)]
      : [item.plant && templateLines(item.plant, role), templateLines(item.standard, role)];
  const lines = compare(ours ?? [], standard);
  const mark = (l: Compared) =>
    l.ours === null
      ? "Added"
      : l.standard === null
        ? "Removed"
        : l.ours !== l.standard && "Changed";
  return (
    <table className="tb" aria-label={`${item.name}: yours and the standard`}>
      <thead>
        <tr>
          <th style={{ width: "30%" }}>{KIND[item.kind]}</th>
          {ours && <th>Yours</th>}
          <th>Standard</th>
          {ours && <th aria-label="Change" />}
        </tr>
      </thead>
      {[...new Set(lines.map((l) => l.section))].map((section) => (
        <tbody key={section}>
          {lines
            .filter((l) => l.section === section)
            .map((l, i) => (
              <Fragment key={l.what}>
                {i === 0 && section !== lines[0]!.section && (
                  <tr className="sub">
                    <th scope="rowgroup" colSpan={4}>
                      {section}
                    </th>
                  </tr>
                )}
                <tr>
                  <td className="wn">{l.what}</td>
                  {ours && <td className="wn">{l.ours ?? "—"}</td>}
                  <td className="wn">{l.standard ?? "—"}</td>
                  {ours && <td>{mark(l) && <Pill tone="warning">{mark(l)}</Pill>}</td>}
                </tr>
              </Fragment>
            ))}
        </tbody>
      ))}
    </table>
  );
}

function ContentTable({
  items,
  actions,
}: {
  items: ContentItem[];
  actions: (item: ContentItem) => React.ReactNode;
}) {
  const typeName = useTypeName();
  const [open, setOpen] = useState<string | null>(null);
  return (
    <div className="tw">
      <table className="tb">
        <thead>
          <tr>
            <th>What</th>
            <th>Name</th>
            <th>Equipment type</th>
            <th>State</th>
            <th aria-label="Decision" />
          </tr>
        </thead>
        <tbody>
          {items.map((i) => {
            const on = open === keyOf(i);
            return (
              <Fragment key={keyOf(i)}>
                <tr className={on ? "on" : undefined}>
                  <td>{KIND[i.kind]}</td>
                  <td>
                    <button
                      type="button"
                      className="idc"
                      aria-expanded={on}
                      onClick={() => setOpen(on ? null : keyOf(i))}
                    >
                      {i.name}
                    </button>
                  </td>
                  <td>{typeName(i.asset_type)}</td>
                  <td>
                    <Pill tone={STATE[i.state].tone} title={STATE[i.state].text || undefined}>
                      {i.state === "own" && !i.plant ? "Left out" : STATE[i.state].label}
                    </Pill>
                  </td>
                  <td className="r">
                    <span style={{ display: "inline-flex", gap: 6 }}>{actions(i)}</span>
                  </td>
                </tr>
                {on && (
                  <tr>
                    <td colSpan={5}>
                      <Comparison item={i} />
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
