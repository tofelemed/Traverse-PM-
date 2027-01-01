import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";

import { type Comparison, fetchComparison } from "../../api/assets";
import { Chart } from "../../components/Chart";
import { ChartControls } from "../../components/ChartGroup";
import { useChartGroup, useSettledWindow } from "../../components/chartModel";
import { FilterBar, FilterSelect } from "../../components/filters";
import { Empty, HowTo, Icon, ICONS, Panel } from "../../components/ui";
import { unread } from "../../components/unread";
import { type Alike, LINES, MAX_OTHERS, chosenOthers, linePoints } from "./compareModel";

/**
 * This machine beside others of its type: Health, and one measurement, over the period of the
 * page. The address keeps what was chosen. Nothing is concluded from the difference.
 */
export function CompareTab({ assetId, alike }: { assetId: number; alike: Alike[] }) {
  const [params, setParams] = useSearchParams();
  const group = useChartGroup()!;
  const shown = useSettledWindow(group.window);
  const others = chosenOthers(params.get("with"), alike);
  const role = params.get("role");
  const comparison = useQuery({
    queryKey: ["comparison", assetId, others, role, shown.from, shown.to],
    queryFn: ({ signal }) =>
      fetchComparison(assetId, others, role, new Date(shown.from), new Date(shown.to), signal),
    placeholderData: keepPreviousData,
  });
  const keep = (name: string, value: string) => {
    params.set(name, value);
    setParams(params, { replace: true });
  };
  const data = comparison.data;
  const wait = data ? null : unread([comparison]);
  const left = alike.filter((a) => !others.includes(a.node.id));
  const name = (id: number) => alike.find((a) => a.node.id === id)!.node.code;
  return (
    <Panel
      title="Machines of the same type"
      actions={
        <HowTo title="Gaps in a line">
          A line stops while the model of the machine was not in its operating mode. Without a model
          everything measured is shown.
        </HowTo>
      }
    >
      <FilterBar label="Comparison" end={<ChartControls group={group} />}>
        {data && data.measurements.length > 0 && (
          <FilterSelect
            label="Measurement"
            wide
            all={null}
            value={data.role ?? ""}
            options={data.measurements.map((m) => ({ value: m.role, label: m.name }))}
            onChange={(v) => keep("role", v)}
          />
        )}
        {left.length > 0 && others.length < MAX_OTHERS && (
          <FilterSelect
            label="Compare with"
            wide
            all="Choose a machine"
            value=""
            options={left.map((a) => ({
              value: String(a.node.id),
              label: `${a.node.code} ${a.node.name}`,
            }))}
            onChange={(v) => keep("with", [...others, v].join(","))}
          />
        )}
        {others.map((id) => (
          <button
            key={id}
            type="button"
            className="btn btn-s"
            aria-label={`Leave out ${name(id)}`}
            onClick={() => keep("with", others.filter((o) => o !== id).join(","))}
          >
            {name(id)}
            <Icon d={ICONS.close} size={16} />
          </button>
        ))}
      </FilterBar>
      {alike.length === 0 ? (
        <Empty>No other equipment of this type.</Empty>
      ) : (
        (wait ?? <Charts data={data!} />)
      )}
    </Panel>
  );
}

function Charts({ data }: { data: Comparison }) {
  const group = useChartGroup()!;
  const { from, to } = group.extent;
  const measured = data.measurements.find((m) => m.role === data.role);
  const lines = (values: (m: Comparison["machines"][number]) => (number | null)[], unit?: string) =>
    data.machines.map((m, i) => ({
      points: linePoints(data, values(m)),
      cls: LINES[i]!,
      name: m.code,
      unit,
    }));
  const without = (has: (m: Comparison["machines"][number]) => boolean) =>
    data.machines.filter((m) => !has(m)).map((m) => m.code);
  const unscored = without((m) => m.health.some((v) => v !== null));
  const untagged = without((m) => m.tag !== null);
  return (
    <div className="col">
      <div>
        <Chart
          from={from}
          to={to}
          height={240}
          yMin={0}
          yMax={100}
          yTitle="Health"
          label="Health of each machine"
          series={lines((m) => m.health)}
        />
        <Names data={data} />
        {unscored.length > 0 && (
          <p className="meta">No Health in this period: {unscored.join(", ")}.</p>
        )}
      </div>
      {measured ? (
        <div>
          <Chart
            from={from}
            to={to}
            height={240}
            unit={data.unit}
            yTitle={`${measured.name}, ${data.unit}`}
            label={`${measured.name} of each machine`}
            series={lines((m) => m.values, data.unit)}
          />
          <Names data={data} />
          {untagged.length > 0 && (
            <p className="meta">No tag for this measurement: {untagged.join(", ")}.</p>
          )}
        </div>
      ) : (
        <Empty>No tag of this machine has a role yet.</Empty>
      )}
    </div>
  );
}

/** Which line is which machine, by colour and dash. */
function Names({ data }: { data: Comparison }) {
  return (
    <div className="lg">
      {data.machines.map((m, i) => (
        <span key={m.asset_id}>
          <i className={`k-${LINES[i]}`} />
          {m.name.includes(m.code) ? m.name : `${m.name} ${m.code}`}
        </span>
      ))}
    </div>
  );
}
