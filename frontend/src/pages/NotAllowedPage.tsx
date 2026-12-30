import { Link } from "react-router-dom";

import type { Permission } from "../api/auth";
import type { Screen } from "../app/screens";
import { PageHeader, Panel } from "../components/ui";

const WHO: Partial<Record<Permission, string>> = {
  registry: "Model Engineers and Administrators",
  models: "Model Engineers and Administrators",
  administration: "Administrators",
  audit_log: "Administrators",
};

/** In place of a screen the user's role does not include (ARC §9.2). */
export function NotAllowedPage({ screen }: { screen: Screen }) {
  const who = screen.needs && WHO[screen.needs];
  return (
    <>
      <PageHeader title={screen.title} />
      <Panel>
        <p>
          Your role does not include this page.{who ? ` It is available to ${who}.` : ""} An
          administrator can change your role. <Link to="/fleet">Go to the overview</Link>.
        </p>
      </Panel>
    </>
  );
}
