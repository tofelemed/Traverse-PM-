import { useEffect, useState } from "react";
import { useRouteError } from "react-router-dom";

import { browser, isMissingFile, mayReload } from "../app/reload";
import { PageHeader } from "../components/ui";

/** In place of a page that failed to open or to draw; the menu beside it stays usable. */
export function ErrorPage() {
  const error = useRouteError();
  const missing = isMissingFile(error);
  const [reloading] = useState(() => missing && mayReload());
  useEffect(() => {
    if (reloading) browser.reload();
  }, [reloading]);
  if (reloading) return <p className="sec s13">Loading…</p>;
  const detail = error instanceof Error ? error.message : "";
  return (
    <>
      <PageHeader title="This page could not be opened" />
      <div className="notice bad read-error" role="alert">
        <div>
          {missing
            ? "The application was probably updated while this page was open."
            : "Reload the page. If the error returns, report this message to your administrator."}
          {!missing && detail && <div className="meta">{detail}</div>}
        </div>
        <button className="btn btn-p btn-sm" type="button" onClick={() => browser.reload()}>
          Reload
        </button>
      </div>
    </>
  );
}
