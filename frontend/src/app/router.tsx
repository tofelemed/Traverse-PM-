import {
  type ComponentType,
  type LazyExoticComponent,
  type ReactNode,
  Suspense,
  lazy,
} from "react";
import { Navigate, type RouteObject, useLocation, useParams } from "react-router-dom";

import { AppShell } from "../layout/AppShell";
import { ErrorPage } from "../pages/ErrorPage";
import { NotFoundPage } from "../pages/NotFoundPage";
import { Placeholder } from "../pages/Placeholder";
import { NotAllowedPage } from "../pages/NotAllowedPage";
import { SignInPage } from "../pages/SignInPage";
import { RequireAuth } from "./auth";
import { movedTo } from "./legacy";
import { useCan } from "./permissions";
import { useMe } from "./session";
import { nodesOfLevel, useScope } from "./scope";
import { SCREENS, type Screen, startOf } from "./screens";

type Page = LazyExoticComponent<ComponentType>;
const page = <K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K): Page =>
  lazy(() => load().then((m) => ({ default: m[name] })));

/** Screen id -> page component. Pages load on demand, so charts stay out of the first load. */
const PAGES: Record<string, Page> = {
  overview: page(() => import("../pages/find/OverviewPage"), "OverviewPage"),
  units: page(() => import("../pages/find/UnitsPage"), "UnitsPage"),
  unit: page(() => import("../pages/find/UnitPage"), "UnitPage"),
  equipment: page(() => import("../pages/find/EquipmentPage"), "EquipmentPage"),
  analysis: page(() => import("../pages/check/AnalysisPage"), "AnalysisPage"),
  alerts: page(() => import("../pages/alerts/AlertsPage"), "AlertsPage"),
  sensors: page(() => import("../pages/check/SensorsPage"), "SensorsPage"),
  actions: page(() => import("../pages/act/ActionsPage"), "ActionsPage"),
  cases: page(() => import("../pages/act/CasesPage"), "CasesPage"),
  case: page(() => import("../pages/act/CasePage"), "CasePage"),
  performance: page(() => import("../pages/reports/ReportsPage"), "ReportsPage"),
  models: page(() => import("../pages/Framed"), "ModelManagementPage"),
  builder: page(() => import("../pages/Framed"), "NewModelPage"),
  version: page(() => import("../pages/Framed"), "ModelVersionPage"),
  queue: page(() => import("../pages/models/QueuePage"), "QueuePage"),
  library: page(() => import("../pages/setup/FailureModesPage"), "FailureModesPage"),
  setup: page(() => import("../pages/setup/SetupOverviewPage"), "SetupOverviewPage"),
  plant: page(() => import("../pages/setup/PlantEquipmentPage"), "PlantEquipmentPage"),
  "add-equipment": page(() => import("../pages/setup/AddEquipmentPage"), "AddEquipmentPage"),
  types: page(() => import("../pages/setup/EquipmentLibraryPage"), "EquipmentLibraryPage"),
  tags: page(() => import("../pages/setup/TagMappingPage"), "TagMappingPage"),
  calculated: page(() => import("../pages/setup/CalculatedValuePage"), "CalculatedValuePage"),
  history: page(() => import("../pages/setup/HistoricalDataPage"), "HistoricalDataPage"),
  live: page(() => import("../pages/system/IngestionPage"), "IngestionPage"),
  admin: page(() => import("../pages/admin/AdministrationPage"), "AdministrationPage"),
  notifications: page(() => import("../pages/system/NotificationsPage"), "NotificationsPage"),
};

/** An old tab address opens its new place. A screen the user's role does not include says so,
 * instead of showing empty data. */
function Allowed({ screen, children }: { screen: Screen; children: ReactNode }) {
  const may = useCan();
  const { pathname, search } = useLocation();
  const params = useParams();
  const moved = movedTo(pathname, search);
  if (moved) return <Navigate to={moved} replace />;
  // "/assets/abc": an address nobody was given by the application.
  if (Object.values(params).some((v) => v && v !== "new" && !/^\d+$/.test(v)))
    return <NotFoundPage />;
  return screen.needs && !may(screen.needs) ? <NotAllowedPage screen={screen} /> : children;
}

/** Each role starts on the page of its first question. An operator with one unit starts on it. */
function Start() {
  const me = useMe();
  const { tree } = useScope();
  if (!me.data) return <p className="sec s13">Loading…</p>;
  const start = startOf(me.data);
  if (start !== "/units") return <Navigate to={start} replace />;
  if (!tree.length) return <p className="sec s13">Loading…</p>;
  const units = nodesOfLevel(tree, "unit");
  return <Navigate to={units.length === 1 ? `/units/${units[0]!.id}` : start} replace />;
}

/** Addresses of earlier menus open their new place. */
function Redirector() {
  const { pathname, search } = useLocation();
  const target = movedTo(pathname, search);
  return target ? <Navigate to={target} replace /> : <NotFoundPage />;
}

export const routes: RouteObject[] = [
  { path: "/sign-in", element: <SignInPage /> },
  {
    errorElement: <ErrorPage />,
    element: (
      <RequireAuth>
        <AppShell />
      </RequireAuth>
    ),
    children: [
      {
        errorElement: <ErrorPage />, // inside the frame, so the menu stays
        children: [
          { index: true, element: <Start /> },
          ...SCREENS.map((screen) => {
            const Component = PAGES[screen.id];
            return {
              path: screen.path,
              element: (
                <Allowed screen={screen}>
                  <Suspense fallback={<p className="sec s13">Loading…</p>}>
                    {Component ? <Component /> : <Placeholder title={screen.title} />}
                  </Suspense>
                </Allowed>
              ),
            };
          }),
          { path: "*", element: <Redirector /> },
        ],
      },
    ],
  },
];
