import { useTab } from "../../app/useTab";
import { PageTabs } from "../../components/ui";
import { EquipmentRegisterPage } from "./EquipmentRegisterPage";
import { HierarchyPage } from "./HierarchyPage";

/** The plant as a tree (ISA-95), and its equipment as a list with what each still needs. */
export function PlantEquipmentPage() {
  const [view, setView] = useTab("view", ["tree", "list"]);
  return (
    <PageTabs
      title="Plant and equipment"
      value={view}
      onChange={setView}
      tabs={[
        { value: "tree", label: "Plant tree" },
        { value: "list", label: "Equipment list" },
      ]}
    >
      {view === "list" ? <EquipmentRegisterPage /> : <HierarchyPage />}
    </PageTabs>
  );
}
