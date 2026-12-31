import { useTab } from "../../app/useTab";
import { PageTabs } from "../../components/ui";
import { DataQualityPage } from "../Framed";
import { SensorHealthPage } from "./SensorHealthPage";

/** The state of every sensor, and beside it the rules that decide that state. */
export function SensorsPage() {
  const [tab, setTab] = useTab("tab", ["health", "rules"]);
  return (
    <PageTabs
      title="Sensor health"
      value={tab}
      onChange={setTab}
      tabs={[
        { value: "health", label: "Sensors" },
        { value: "rules", label: "Data-quality rules" },
      ]}
    >
      {tab === "rules" ? <DataQualityPage /> : <SensorHealthPage />}
    </PageTabs>
  );
}
