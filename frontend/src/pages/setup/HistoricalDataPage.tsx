import { useTab } from "../../app/useTab";
import { PageTabs } from "../../components/ui";
import { HistoryConnections } from "./HistoryConnections";
import { HistoryPage } from "./HistoryPage";

/** What history is stored, and the systems more can be read from. */
export function HistoricalDataPage() {
  const [tab, setTab] = useTab("tab", ["stored", "connections"]);
  return (
    <PageTabs
      title="Historical data"
      value={tab}
      onChange={setTab}
      tabs={[
        { value: "stored", label: "Stored history" },
        { value: "connections", label: "History connections" },
      ]}
    >
      {tab === "connections" ? <HistoryConnections /> : <HistoryPage />}
    </PageTabs>
  );
}
