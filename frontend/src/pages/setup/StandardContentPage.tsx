import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type ContentItem, decideStandardContent } from "../../api/standardContent";
import { useAnnounce } from "../../app/liveContext";
import {
  Dialog,
  Empty,
  HowTo,
  Loading,
  PageHeader,
  Panel,
  Pill,
  Problems,
} from "../../components/ui";
import { useStandardContent, waitingContent } from "./standardContentModel";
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
        sub={
          content.data
            ? `Failure modes and model templates of release ${content.data.release}, against this installation's`
            : undefined
        }
        actions={
          <HowTo title="How standard content works">
            Each release brings failure modes and model templates. An upgrade does not change your
            own: it offers what is new here, and a model engineer decides. A version you keep is
            offered again only when the standard changes. Existing models are not affected.
          </HowTo>
        }
      />
      <Panel
        title={`To decide (${waiting.length})`}
        actions={
          untouched.length > 1 && (
            <button
              className="btn btn-p btn-sm"
              type="button"
              disabled={decide.isPending}
              onClick={() => decide.mutate({ decision: "take_over", items: untouched })}
            >
              Take over all new and updated ({untouched.length})
            </button>
          )
        }
      >
        <Problems messages={content.isError ? errorMessages(content.error) : []} />
        <Problems messages={decide.isError ? errorMessages(decide.error) : []} />
        {content.isPending ? (
          <Loading />
        ) : waiting.length === 0 ? (
          !content.isError && <Empty>Nothing to decide.</Empty>
        ) : (
          <ContentTable
            items={waiting}
            actions={(i) => (
              <>
                <button
                  className="btn btn-s btn-sm"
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
                  className="btn btn-s btn-sm"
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
                  className="btn btn-s btn-sm"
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
              ? "The standard replaces your template. The audit log keeps yours. Existing models are not affected."
              : "The standard becomes the current version, used from the next diagnosis. Your version stays in the version history."}
          </p>
          <Changes item={replacing} />
        </Dialog>
      )}
    </>
  );
}

function Changes({ item }: { item: ContentItem }) {
  if (item.changes.length === 0) return null;
  return (
    <ul className="meta" style={{ margin: "4px 0 0", paddingLeft: 16 }}>
      {item.changes.map((c) => (
        <li key={c}>{c}</li>
      ))}
    </ul>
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
  return (
    <div className="tw">
      <table className="tb">
        <thead>
          <tr>
            <th>What</th>
            <th>Name</th>
            <th>Equipment type</th>
            <th>State</th>
            <th className="r">Decision</th>
          </tr>
        </thead>
        <tbody>
          {items.map((i) => (
            <tr key={keyOf(i)}>
              <td>{KIND[i.kind]}</td>
              <td>{i.name}</td>
              <td>{typeName(i.asset_type)}</td>
              <td style={{ whiteSpace: "normal" }}>
                <Pill tone={STATE[i.state].tone}>{STATE[i.state].label}</Pill>
                {STATE[i.state].text && <div className="meta">{STATE[i.state].text}</div>}
                {i.state !== "own" && <Changes item={i} />}
              </td>
              <td className="r">
                <span style={{ display: "inline-flex", gap: 6 }}>{actions(i)}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
