import { Link, useLocation, useNavigate } from "react-router-dom";

import { cameFrom, lastVisit } from "../app/lastVisit";
import { findScreen } from "../app/useScreen";
import { Icon } from "./icon";
import { ICONS } from "./icons";

/** Back to the page the user came from; to the page above when this one was opened directly. */
export function BackLink({ parent }: { parent: { label: string; to: string } }) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const from = cameFrom(pathname);
  const elsewhere = from && from.pathname !== parent.to.split("?")[0];
  const label = `Back to ${(elsewhere && findScreen(from.pathname)?.title) || parent.label}`;
  return (
    <Link
      className="iconbtn back"
      to={from ? lastVisit(from.pathname) : lastVisit(parent.to)}
      aria-label={label}
      title={label}
      onClick={(e) => {
        if (!from || e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        void navigate(-from.steps);
      }}
    >
      <Icon d={ICONS.back} size={20} />
    </Link>
  );
}
