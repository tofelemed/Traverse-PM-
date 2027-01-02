import { useMemo, useState } from "react";

import { type Outage, cancelOutage, endOutage } from "../../api/outages";
import { formatDateTime, formatDuration, nameBeside } from "../../app/format";
import { underWay, useOutages, useOutagesChanged } from "../../app/outages";
import { locations } from "../../app/places";
import { find, nodesAbove, useScope } from "../../app/scope";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Reads } from "../../components/Reads";
import { RowMenu } from "../../components/RowMenu";
import { Empty, Panel, RecordLink } from "../../components/ui";
import { ExtendOutageDialog } from "../asset/OutageDialogs";

function stateOf(o: Outage): string {
  const now = Date.now();
  return underWay(o, now)
    ? `Under way, ${formatDuration(Date.parse(o.end_at) - now)} left`
    : `Starts in ${formatDuration(Date.parse(o.start_at) - now)}`;
}

/** The current and the coming outages in scope, with those of the places above it. */
export function OutagesPanel() {
  const { tree, ids, node } = useScope();
  const outages = useOutages();
  const changed = useOutagesChanged();
  const [dialog, setDialog] = useState<{ of: Outage; what: "extend" | "end" | "cancel" }>();
  const above = new Set(node ? nodesAbove(tree, node.id).map((n) => n.id) : []);
  const rows = (outages.data ?? []).filter(
    (o) => ids === null || ids.has(o.asset_id) || above.has(o.asset_id),
  );
  const nameOf = (o: Outage) =>
    find(tree, o.asset_id)?.level === "equipment" ? o.asset_code : o.asset_name;
  const where = useMemo(() => locations(tree), [tree]); // two sites may each have a "Utilities"
  const close = () => setDialog(undefined);
  const chosen = dialog && nameOf(dialog.of);
  const at = (iso: string) => formatDateTime(new Date(iso));
  const may = rows.some((o) => o.can_change);
  return (
    <Panel title="Planned outages">
      <Reads of={[outages]} rows={2}>
        {rows.length === 0 ? (
          <Empty>No outage planned.</Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <caption className="sr">Current and coming planned outages</caption>
              <thead>
                <tr>
                  <th>Place</th>
                  <th>State</th>
                  <th>Start</th>
                  <th>Planned end</th>
                  <th>Reason</th>
                  <th className="only-wide">Planned by</th>
                  {may && <th aria-label="Actions" />}
                </tr>
              </thead>
              <tbody>
                {rows.map((o) => {
                  const level = find(tree, o.asset_id)?.level; // undefined: not for this user
                  const current = underWay(o);
                  return (
                    <tr key={o.id}>
                      <td>
                        {level ? (
                          <RecordLink
                            to={`/${level === "equipment" ? "assets" : "units"}/${o.asset_id}`}
                          >
                            {nameOf(o)}
                          </RecordLink>
                        ) : (
                          nameOf(o)
                        )}{" "}
                        <span className="sec">
                          {level === "equipment"
                            ? nameBeside(o.asset_code, o.asset_name)
                            : where.get(o.asset_id)}
                        </span>
                      </td>
                      <td>{stateOf(o)}</td>
                      <td>{at(o.start_at)}</td>
                      <td>{at(o.end_at)}</td>
                      <td className="wn">{o.reason}</td>
                      <td className="only-wide">{o.planned_by ?? "—"}</td>
                      {may && (
                        <td className="r">
                          {o.can_change && (
                            <RowMenu
                              of={`the outage of ${nameOf(o)}`}
                              actions={[
                                {
                                  label: "Extend",
                                  onSelect: () => setDialog({ of: o, what: "extend" }),
                                },
                                current
                                  ? {
                                      label: "End now",
                                      onSelect: () => setDialog({ of: o, what: "end" }),
                                    }
                                  : {
                                      label: "Cancel",
                                      danger: true,
                                      onSelect: () => setDialog({ of: o, what: "cancel" }),
                                    },
                              ]}
                            />
                          )}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Reads>
      {dialog?.what === "extend" && (
        <ExtendOutageDialog outage={dialog.of} of={chosen!} onClose={close} />
      )}
      {dialog?.what === "end" && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && close()}
          title={`End the outage of ${chosen} now?`}
          consequence="Alerts come again once the equipment runs and has settled."
          confirmLabel="End now"
          onConfirm={async () => {
            await endOutage(dialog.of.id);
            await changed("Outage ended");
          }}
        />
      )}
      {dialog?.what === "cancel" && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && close()}
          title={`Cancel the outage of ${chosen}?`}
          consequence="Monitoring continues as usual."
          confirmLabel="Cancel the outage"
          danger
          onConfirm={async () => {
            await cancelOutage(dialog.of.id);
            await changed("Outage cancelled");
          }}
        />
      )}
    </Panel>
  );
}
