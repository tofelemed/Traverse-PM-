import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { LibraryImportReport } from "../../api/diagnostics";
import { fakeApi } from "../../test/fakeApi";
import { LibraryImportDialog } from "./LibraryImport";

type Item = LibraryImportReport["items"][number];
const SEAL: Item = { asset_type: "pump", code: "seal_leak", action: "created", problem: null };
const BROKEN: Item = {
  asset_type: "pump",
  code: "rubbing",
  action: "refused",
  problem: "Role 'x' is not a role of pump",
};
const FILE = { kind: "pmp.failure-mode-library", format: 1, modes: [{ code: "seal_leak" }] };

function open(items: Item[]) {
  const { calls } = fakeApi({
    "POST /library/import": (c) => {
      const preview = c.query.get("preview") === "true";
      const ok = items.every((i) => i.action !== "refused");
      return { status: 200, body: { preview, imported: !preview && ok, items } };
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <LibraryImportDialog onClose={() => undefined} />
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup() };
}

async function choose(user: ReturnType<typeof userEvent.setup>, text: string) {
  const file = new File([text], "library.json", { type: "application/json" });
  await user.upload(screen.getByLabelText("Library file (.json)"), file);
}

describe("import a failure-mode library", () => {
  it("imports only after a check with nothing refused", async () => {
    const { calls, user } = open([SEAL]);
    expect(screen.getByRole("button", { name: "Import" })).toBeDisabled();
    await choose(user, JSON.stringify(FILE));
    await user.click(screen.getByRole("button", { name: "Check" }));
    await screen.findByText("Valid. Nothing has been saved yet: Import applies it.");
    await user.click(screen.getByRole("button", { name: "Import" }));
    await screen.findByText("Imported.");
    const sent = calls.filter((c) => c.method === "POST");
    expect(sent.map((c) => c.query.get("preview"))).toEqual(["true", "false"]);
    expect(sent[1]!.body).toEqual(FILE);
  });

  it("lists each refusal and keeps Import off", async () => {
    const { user } = open([SEAL, BROKEN]);
    await choose(user, JSON.stringify(FILE));
    await user.click(screen.getByRole("button", { name: "Check" }));
    await screen.findByText("Rejected: 1 mode refused. Nothing was saved.");
    expect(screen.getByText(BROKEN.problem!)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Import" })).toBeDisabled();
  });

  it("says when the file is not JSON", async () => {
    const { calls, user } = open([SEAL]);
    await choose(user, "code,name");
    await waitFor(() => expect(screen.getByText("library.json is not a JSON file.")).toBeVisible());
    expect(screen.getByRole("button", { name: "Check" })).toBeDisabled();
    expect(calls).toHaveLength(0);
  });
});
