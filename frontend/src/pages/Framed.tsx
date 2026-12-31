/** Pages built from the established screen components, inside the Traverse page frame. */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { useMe } from "../app/session";
import { HowTo, PageHeader } from "../components/ui";
import { RulesTab } from "./admin/RulesTab";
import { isModelEngineer } from "./admin/adminModel";
import { BuilderPage } from "./models/BuilderPage";
import { ModelsPage } from "./models/ModelsPage";
import { VersionPage } from "./models/VersionPage";

function Frame({
  title,
  actions,
  children,
}: {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <>
      <PageHeader title={title} actions={actions} />
      <div className="legacy">{children}</div>
    </>
  );
}

export function ModelManagementPage() {
  const me = useMe();
  return (
    <Frame
      title="Models"
      actions={
        <>
          <HowTo title="Model lifecycle">
            A model learns normal behaviour from a healthy period, is tested on a later one, and is
            deployed once its false alerts are acceptable. Retrain it when the plant runs in a new
            way.
          </HowTo>
          {isModelEngineer(me.data) && (
            <Link className="btn btn-s" to="/models?apply=template">
              Apply template
            </Link>
          )}
          {isModelEngineer(me.data) && (
            <Link className="btn btn-p" to="/models/new/build/1">
              New model
            </Link>
          )}
        </>
      }
    >
      <ModelsPage />
    </Frame>
  );
}

export function ModelVersionPage() {
  return <VersionPage />;
}

export function NewModelPage() {
  return <BuilderPage />;
}

export function DataQualityPage() {
  return (
    <Frame
      title="Data-quality rules"
      actions={
        <>
          <HowTo title="Data-quality rules">
            Checks before scoring (NAMUR NE 107): stale, flatline, out of range and spikes. A sensor
            that fails is left out of that cycle. The most specific rules apply.
          </HowTo>
        </>
      }
    >
      <RulesTab />
    </Frame>
  );
}
