import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import { errorMessages } from "../../api/client";
import {
  type HistoryConnection,
  type HistoryReport,
  fetchAllTags,
  fetchHistoryConnections,
  findHistoryTags,
  importFromHistory,
  testHistoryConnection,
} from "../../api/registry";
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
import { ReportTable } from "./ReportTable";
import { periodOf } from "./historyPeriod";
import { useJob } from "./historyJob";

const KIND: Record<string, string> = {
  pi_web_api: "AVEVA PI (PI Web API)",
  iotdb: "Apache IoTDB",
  sql: "SQL database",
};

/** Read history from the plant's historian, or from whatever system keeps it. */
export function HistoryConnections() {
  const [importing, setImporting] = useState<HistoryConnection | null>(null);
  const connections = useQuery({
    queryKey: ["history-connections"],
    queryFn: ({ signal }) => fetchHistoryConnections(signal),
  });
  const list = connections.data ?? [];
  return (
    <>
      <PageHeader
        title="History connections"
        sub="Read history from the historian, or from another system that keeps it"
        actions={
          <HowTo title="History connections">
            The system administrator sets the connections up in a file on the server, because each
            one signs in to a plant system; the interface document (section 4.1) describes it. AVEVA
            PI, Apache IoTDB and SQL databases are supported, and others through a plug-in. A site
            without such a system uploads files on the first tab, or builds up its history from the
            live data.
          </HowTo>
        }
      />
      {connections.isError ? (
        <Problems messages={errorMessages(connections.error)} />
      ) : !connections.data ? (
        <Loading what="connections" />
      ) : list.length === 0 ? (
        <Panel title="No connection is set up">
          <Empty>
            This site has no history connection. Upload files on the first tab, or ask the system
            administrator to set up a connection (PMP_HISTORY_FILE).
          </Empty>
        </Panel>
      ) : (
        <>
          <Panel title={`Connections (${list.length})`}>
            <div className="tw">
              <table className="tb">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>System</th>
                    <th>Data source of its tags</th>
                    <th>Test</th>
                    <th className="r">Import</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((c) => (
                    <Row key={c.name} connection={c} onImport={() => setImporting(c)} />
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
          <TagSearch connections={list} />
        </>
      )}
      {importing && <ImportDialog connection={importing} onClose={() => setImporting(null)} />}
    </>
  );
}

function Row({ connection, onImport }: { connection: HistoryConnection; onImport: () => void }) {
  const test = useMutation({ mutationFn: () => testHistoryConnection(connection.name) });
  return (
    <tr>
      <td className="mono">{connection.name}</td>
      <td>{KIND[connection.kind] ?? connection.kind}</td>
      <td className="mono">{connection.source}</td>
      <td className="wn">
        <button
          className="btn btn-s btn-sm"
          type="button"
          aria-label={`Test ${connection.name}`}
          disabled={test.isPending}
          onClick={() => test.mutate()}
        >
          Test
        </button>{" "}
        <span role="status">
          {test.isPending && <span className="sec s13">Signing in…</span>}
          {test.data && (
            <>
              <Pill tone={test.data.ok ? "success" : "danger"}>
                {test.data.ok ? "Connected" : "Not connected"}
              </Pill>{" "}
              <span className="sec s13">{test.data.message}</span>
            </>
          )}
        </span>
        <Problems messages={test.isError ? errorMessages(test.error) : []} />
      </td>
      <td className="r">
        <button
          className="btn btn-p btn-sm"
          type="button"
          aria-label={`Import from ${connection.name}`}
          onClick={onImport}
        >
          Import
        </button>
      </td>
    </tr>
  );
}

function TagSearch({ connections }: { connections: HistoryConnection[] }) {
  const [name, setName] = useState(connections[0]!.name);
  const [pattern, setPattern] = useState("");
  const [asked, setAsked] = useState<{ name: string; pattern: string } | null>(null);
  const found = useQuery({
    queryKey: ["history-tags", asked],
    queryFn: ({ signal }) => findHistoryTags(asked!.name, asked!.pattern, signal),
    enabled: !!asked,
    retry: false,
  });
  function search(e: SyntheticEvent) {
    e.preventDefault();
    if (pattern.trim()) setAsked({ name, pattern: pattern.trim() });
  }
  return (
    <Panel title="Find a tag in the system">
      <form className="chips" style={{ alignItems: "center" }} onSubmit={search}>
        {connections.length > 1 && (
          <select
            className="sl"
            aria-label="Connection"
            style={{ width: 200 }}
            value={name}
            onChange={(e) => setName(e.target.value)}
          >
            {connections.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
        )}
        <input
          className="in"
          style={{ width: 280 }}
          aria-label="Tag name in the system"
          placeholder="FIC10*, with * for any text"
          value={pattern}
          onChange={(e) => setPattern(e.target.value)}
        />
        <button className="btn btn-s" type="submit" disabled={!pattern.trim() || found.isFetching}>
          Search
        </button>
      </form>
      <Problems messages={found.isError ? errorMessages(found.error) : []} />
      {found.isFetching && <p className="sec s13">Searching…</p>}
      {found.data &&
        (found.data.length === 0 ? (
          <Empty>No tag of {asked?.name} matches.</Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Name in {asked?.name}</th>
                  <th>Unit</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
                {found.data.map((t) => (
                  <tr key={t.name}>
                    <td className="mono">{t.name}</td>
                    <td>{t.unit || "—"}</td>
                    <td className="w">{t.description || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </Panel>
  );
}

const EVERY = [
  { value: "60", label: "1-minute averages" },
  { value: "300", label: "5-minute averages" },
  { value: "3600", label: "1-hour averages" },
  { value: "", label: "As recorded" },
];

function ImportDialog({
  connection,
  onClose,
}: {
  connection: HistoryConnection;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [first, setFirst] = useState("");
  const [last, setLast] = useState("");
  const [every, setEvery] = useState("60");
  const [mode, setMode] = useState<"skip" | "overwrite">("skip");
  const [tags, setTags] = useState<string[]>([]);
  const [now] = useState(() => Date.now());
  const period = periodOf(first, last, now);
  const known = useQuery({ queryKey: ["tags", "all"], queryFn: () => fetchAllTags() });
  const own = (known.data ?? [])
    .filter((t) => t.source.toLowerCase() === connection.source.toLowerCase())
    .map((t) => t.source_name)
    .sort();
  const start = useMutation({
    mutationFn: (preview: boolean) =>
      importFromHistory(connection.name, {
        ...period!,
        tags,
        every_s: every ? Number(every) : null,
        mode,
        preview,
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["imports"] }),
  });
  const job = useJob(start.data ?? null);
  const running =
    start.isPending ||
    (!!start.data && !["succeeded", "failed"].includes(job.data?.status ?? "queued"));
  const report =
    job.data?.status === "succeeded" ? (job.data.result as HistoryReport | null) : null;
  const imported = !!report && !report.error && !start.data?.preview;
  const change = <T,>(set: (value: T) => void) => {
    return (value: T) => {
      set(value);
      start.reset(); // a check no longer describes the request
    };
  };
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Import from ${connection.name}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            {imported || (running && start.data?.preview === false) ? "Close" : "Cancel"}
          </button>
          {!imported && (
            <>
              <button
                className="btn btn-s"
                type="button"
                disabled={!period || running}
                onClick={() => start.mutate(true)}
              >
                Check first
              </button>
              <button
                className="btn btn-p"
                type="button"
                disabled={!period || running}
                onClick={() => start.mutate(false)}
              >
                Import
              </button>
            </>
          )}
        </>
      }
    >
      <fieldset disabled={running || imported} style={{ border: 0, padding: 0, margin: 0 }}>
        <div className="fg">
          <div className="fld">
            <label htmlFor="hc-a">First day</label>
            <input
              id="hc-a"
              className="in"
              type="date"
              value={first}
              onChange={(e) => change(setFirst)(e.target.value)}
            />
          </div>
          <div className="fld">
            <label htmlFor="hc-b">Last day</label>
            <input
              id="hc-b"
              className="in"
              type="date"
              value={last}
              onChange={(e) => change(setLast)(e.target.value)}
            />
          </div>
          <div className="fld">
            <label htmlFor="hc-e">Values</label>
            <select
              id="hc-e"
              className="sl"
              value={every}
              onChange={(e) => change(setEvery)(e.target.value)}
            >
              {EVERY.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
          <div className="fld">
            <label htmlFor="hc-m">Samples already stored</label>
            <select
              id="hc-m"
              className="sl"
              value={mode}
              onChange={(e) => change(setMode)(e.target.value as "skip" | "overwrite")}
            >
              <option value="skip">Keep the stored value</option>
              <option value="overwrite">Replace with the system&apos;s</option>
            </select>
          </div>
        </div>
        <div className="fld">
          <label htmlFor="hc-t">
            Tags ({tags.length || `all ${own.length}`} of {connection.source})
          </label>
          <select
            id="hc-t"
            className="sl"
            multiple
            size={6}
            style={{ height: "auto" }}
            value={tags}
            onChange={(e) =>
              change(setTags)(Array.from(e.target.selectedOptions).map((o) => o.value))
            }
          >
            {own.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
          <span className="meta">
            Choose none to read every registered tag. Hold Ctrl or Cmd to choose several.
          </span>
        </div>
      </fieldset>
      {first && last && !period && (
        <Problems messages={["The first day must not be after the last day, or in the future."]} />
      )}
      <Problems messages={start.isError ? errorMessages(start.error) : []} />
      <div role="status">
        {running && (
          <p className="sec s13">
            {start.data?.preview === false ? "Importing" : "Checking"}
            {job.data?.progress != null ? `, ${Math.round(job.data.progress)} %` : ""}…{" "}
            {start.data?.preview === false &&
              "The import continues when you close this; see Past uploads on the first tab."}
          </p>
        )}
        {job.data?.error && <Problems messages={[job.data.error]} />}
        {report?.error && <Problems messages={[report.error]} />}
        {report && !report.error && <SystemReport report={report} />}
      </div>
    </Dialog>
  );
}

function SystemReport({ report }: { report: HistoryReport }) {
  const h = report.history;
  const failed = Object.entries(h?.failed_tags ?? {});
  return (
    <>
      {h && (
        <p className="s13">
          {h.readings.toLocaleString()} values read of {h.tags} {h.tags === 1 ? "tag" : "tags"}.
          {h.empty_tags.length > 0 &&
            ` No history in this period: ${h.empty_tags.slice(0, 5).join(", ")}${h.empty_tags.length > 5 ? ` and ${h.empty_tags.length - 5} more` : ""}.`}
        </p>
      )}
      <Problems messages={failed.slice(0, 5).map(([tag, why]) => `${tag} was not read: ${why}`)} />
      {report.rows_read !== undefined && <ReportTable report={report} />}
    </>
  );
}
