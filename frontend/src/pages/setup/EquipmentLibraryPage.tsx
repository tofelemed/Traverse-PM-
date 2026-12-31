import { useTab } from "../../app/useTab";
import { PageTabs } from "../../components/ui";
import { RolesPage } from "./RolesPage";
import { TypesPage } from "./TypesPage";

/** The equipment types and the catalogue of sensor roles they are made of. */
export function EquipmentLibraryPage() {
  const [tab, setTab] = useTab("tab", ["types", "roles"]);
  return (
    <PageTabs
      title="Equipment library"
      value={tab}
      onChange={setTab}
      tabs={[
        { value: "types", label: "Types" },
        { value: "roles", label: "Role catalogue" },
      ]}
    >
      {tab === "roles" ? <RolesPage /> : <TypesPage />}
    </PageTabs>
  );
}
