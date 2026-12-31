import { useTab } from "../../app/useTab";
import { PageHeader, PageTabs, Panel } from "../../components/ui";
import { AuditPage } from "../system/AuditPage";
import { PlantPage } from "../system/PlantPage";
import { PriorityMatrixPage } from "../system/PriorityMatrixPage";
import { RetentionPage } from "../system/RetentionPage";
import { UsersPage } from "../system/UsersPage";
import { NotificationLogTab } from "./NotificationLogTab";

const TABS = [
  { value: "users", label: "Users" },
  { value: "keys", label: "API keys" },
  { value: "roles", label: "Roles" },
  { value: "notification-log", label: "Notification log" },
  { value: "priority", label: "Priority matrix" },
  { value: "retention", label: "Retention" },
  { value: "plant", label: "Plant settings" },
  { value: "audit", label: "Audit log" },
] as const;

/** Everything an administrator sets or looks up, under one menu entry. */
export function AdministrationPage() {
  const [tab, setTab] = useTab(
    "tab",
    TABS.map((t) => t.value),
  );
  return (
    <PageTabs title="Administration" value={tab} onChange={setTab} tabs={TABS}>
      {tab === "notification-log" ? (
        <>
          <PageHeader title="Notification log" sub="Every e-mail sent, held back or failed" />
          <Panel className="fill">
            <div className="legacy">
              <NotificationLogTab />
            </div>
          </Panel>
        </>
      ) : tab === "priority" ? (
        <PriorityMatrixPage />
      ) : tab === "retention" ? (
        <RetentionPage />
      ) : tab === "plant" ? (
        <PlantPage />
      ) : tab === "audit" ? (
        <AuditPage />
      ) : (
        <UsersPage tab={tab} />
      )}
    </PageTabs>
  );
}
