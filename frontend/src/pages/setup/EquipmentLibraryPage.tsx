import { useCan } from "../../app/permissions";
import { useTab } from "../../app/useTab";
import { PageTabs } from "../../components/ui";
import { RolesPage } from "./RolesPage";
import { StandardContentPage } from "./StandardContentPage";
import { TypesPage } from "./TypesPage";

/** The equipment types, the catalogue of sensor roles they are made of, and what a release
 * brings for them. */
export function EquipmentLibraryPage() {
  const decides = useCan()("failure_modes");
  const [chosen, setTab] = useTab("tab", ["types", "roles", "standard"]);
  const tab = chosen === "standard" && !decides ? "types" : chosen;
  return (
    <PageTabs
      title="Equipment library"
      value={tab}
      onChange={setTab}
      tabs={[
        { value: "types", label: "Types" },
        { value: "roles", label: "Role catalogue" },
        ...(decides ? [{ value: "standard", label: "Standard content" }] : []),
      ]}
    >
      {tab === "roles" ? (
        <RolesPage />
      ) : tab === "standard" ? (
        <StandardContentPage />
      ) : (
        <TypesPage />
      )}
    </PageTabs>
  );
}
