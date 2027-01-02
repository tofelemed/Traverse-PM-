import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ConfirmDialog } from "./ConfirmDialog";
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

  it("goes to what is beside a record that was removed, not to the top of the page", async () => {
    function List() {
      const [rows, setRows] = useState(["P-101", "P-102"]);
      const [asked, setAsked] = useState(false);
      return (
        <>
          <button type="button">Top</button>
          <ul>
            {rows.map((r) => (
              <li key={r}>
                <RowMenu of={r} actions={[{ label: "Remove", onSelect: () => setAsked(true) }]} />
              </li>
            ))}
          </ul>
          <ConfirmDialog
            open={asked}
            onOpenChange={setAsked}
            title="Remove P-102?"
            consequence=""
            confirmLabel="Remove"
            // The list is read again after the dialog has closed.
            onConfirm={() => void setTimeout(() => setRows(["P-101"]), 50)}
          />
        </>
      );
    }
    const user = userEvent.setup();
    render(<List />);
    await user.click(screen.getByRole("button", { name: /P-102/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: /P-102/ })).toBeNull());
    await waitFor(() => expect(screen.getByRole("button", { name: /P-101/ })).toHaveFocus());
  });
});

describe("the browser's back under a dialog", () => {
  it("asks before it drops what was typed, and leaves the page on a yes", async () => {
    const user = userEvent.setup();
    const router = createMemoryRouter(
      [
        { path: "/before", element: "Before" },
        { path: "/form", element: <Page /> },
      ],
      { initialEntries: ["/before", "/form"] },
    );
    render(<RouterProvider router={router} />);
    await user.click(screen.getByRole("button", { name: "Add" }));
    await user.type(screen.getByLabelText("Name"), "P-103");
    void router.navigate(-1);
    expect(await screen.findByText("Leave without saving?")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Name")).toHaveValue("P-103");
    void router.navigate(-1);
    await user.click(await screen.findByRole("button", { name: "Leave" }));
    expect(await screen.findByText("Before")).toBeVisible();
  });

  it("leaves at once when nothing was typed", async () => {
    const user = userEvent.setup();
    const router = createMemoryRouter(
      [
        { path: "/before", element: "Before" },
        { path: "/form", element: <Page /> },
      ],
      { initialEntries: ["/before", "/form"] },
    );
    render(<RouterProvider router={router} />);
    await user.click(screen.getByRole("button", { name: "Add" }));
    void router.navigate(-1);
    expect(await screen.findByText("Before")).toBeVisible();
  });
});
