import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { RowMenu } from "./RowMenu";
import { Dialog } from "./ui";

function Page() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Add
      </button>
      <RowMenu of="P-101" actions={[{ label: "Edit", onSelect: () => setOpen(true) }]} />
      <Dialog open={open} onOpenChange={setOpen} title="Equipment">
        <label>
          Name <input />
        </label>
      </Dialog>
    </>
  );
}

describe("focus in a dialog", () => {
  it("starts in the first field and returns to the button that opened it", async () => {
    const user = userEvent.setup();
    render(<Page />);
    await user.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(screen.getByLabelText("Name")).toHaveFocus());
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.getByRole("button", { name: "Add" })).toHaveFocus());
  });

  it("returns to the menu of the row, whose choice is gone", async () => {
    const user = userEvent.setup();
    render(<Page />);
    const menu = screen.getByRole("button", { name: /P-101/ });
    await user.click(menu);
    await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
    await waitFor(() => expect(screen.getByLabelText("Name")).toHaveFocus());
    await user.keyboard("{Escape}");
    await waitFor(() => expect(menu).toHaveFocus());
  });
});
