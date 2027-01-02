import * as DropdownMenu from "@radix-ui/react-dropdown-menu";

import { Icon, ICONS } from "./ui";

export interface RowAction {
  label: string;
  onSelect: () => void;
  danger?: boolean;
  disabled?: boolean;
}

/** The actions of one table row behind a single small button, so that rows stay level. */
export function RowMenu({
  of,
  actions,
}: {
  of: string;
  actions: (RowAction | false | null | undefined)[];
}) {
  const shown = actions.filter((a): a is RowAction => !!a);
  if (!shown.length) return null;
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger className="iconbtn dots" aria-label={`Actions for ${of}`}>
        <Icon d={ICONS.more} size={16} />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="menu" align="end" sideOffset={2}>
          {shown.map((a) => (
            <DropdownMenu.Item
              key={a.label}
              className={`menu-item${a.danger ? " t-danger" : ""}`}
              disabled={a.disabled}
              onSelect={a.onSelect}
            >
              {a.label}
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
