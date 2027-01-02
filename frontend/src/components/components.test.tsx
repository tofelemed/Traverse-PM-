import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { NUMBER_HINT } from "../app/numbers";
import { ConfirmDialog } from "./ConfirmDialog";
import { HealthBar } from "./HealthBar";
import { NumberInput } from "./NumberInput";
import { StatusChip } from "./StatusChip";
import { BANDS, SEVERITIES, bandLook, type Ne107 } from "./status";

const NE107: Ne107[] = [
  "Good",
  "Failure",
  "Out of specification",
  "Maintenance required",
  "Function check",
];

describe("no status by colour alone (PDS §3.2, WCAG 1.4.1)", () => {
  const cases = [
    ...BANDS.map((value) => ({ kind: "band" as const, value })),
    ...SEVERITIES.map((value) => ({ kind: "severity" as const, value })),
    ...NE107.map((value) => ({ kind: "ne107" as const, value })),
  ];

  it.each(cases)("$kind $value is a pill with a text label", (props) => {
    const { container } = render(<StatusChip {...props} />);
    expect(container.querySelector(".pill .d")).not.toBeNull();
    expect(container.textContent?.trim().length).toBeGreaterThan(2);
  });

  it("gives each health band its own shape, so bands differ in greyscale", () => {
    const shapes = BANDS.map((band) => bandLook(band).shape);
    expect(new Set(shapes).size).toBe(BANDS.length);
  });

  it("uses the labels of the design spec", () => {
    render(
      <>
        <StatusChip kind="band" value="Alert" />
        <StatusChip kind="band" value="Unknown" detail="insufficient data" />
        <StatusChip kind="ne107" value="Failure" detail="flatline" />
      </>,
    );
    expect(screen.getByText("Alert")).toBeInTheDocument();
    expect(screen.getByText(/^Unknown/).textContent).toBe("Unknown — insufficient data");
    expect(screen.getByText(/^Failure/).textContent).toBe("Failure: flatline");
  });
});

describe("health", () => {
  it("HealthBar is a meter with limit ticks, and a dash without a score", () => {
    const { container } = render(<HealthBar health={41.6} warningAt={60} alertAt={40} />);
    const meter = screen.getByRole("meter", { name: "Health" });
    expect(meter).toHaveAttribute("aria-valuenow", "42");
    expect(container.querySelectorAll(".health-bar-tick")).toHaveLength(2);
    render(<HealthBar health={null} />);
    expect(screen.getByLabelText("Health: no score")).toHaveTextContent("—");
  });
});

describe("ConfirmDialog (PDS §6)", () => {
  it("states the consequence and needs a reason before confirming", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onOpenChange = vi.fn();
    render(
      <ConfirmDialog
        open
        onOpenChange={onOpenChange}
        title="Shelve 2 alerts"
        consequence="They stop notifying until the shelf ends."
        confirmLabel="Shelve"
        reasonLabel="Reason"
        onConfirm={onConfirm}
      />,
    );
    const dialog = screen.getByRole("dialog", { name: "Shelve 2 alerts" });
    expect(dialog).toHaveAccessibleDescription("They stop notifying until the shelf ends.");
    const confirm = within(dialog).getByRole("button", { name: "Shelve" });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/Reason/), "  sensor work on P-104A ");
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledWith("sensor work on P-104A");
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("keeps the dialog open and says why when the action fails", async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    render(
      <ConfirmDialog
        open
        onOpenChange={onOpenChange}
        title="Retire model"
        consequence="Scoring stops for good."
        confirmLabel="Retire"
        danger
        onConfirm={() => Promise.reject(new Error("Only a Deployed version can be retired."))}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Retire" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Only a Deployed version can be retired.",
    );
    expect(onOpenChange).not.toHaveBeenCalled();
  });
});

describe("a number field", () => {
  it("reads a decimal comma, and says when a text is no clear number", async () => {
    const values: (number | null)[] = [];
    const user = userEvent.setup();
    function Hours() {
      const [hours, setHours] = useState<number | null>(8);
      const change = (v: number | null) => {
        values.push(v);
        setHours(v);
      };
      return <NumberInput aria-label="Hours" value={hours} onChange={change} />;
    }
    render(<Hours />);
    const field = screen.getByLabelText("Hours");
    await user.clear(field);
    expect(values.at(-1)).toBeNull();
    await user.type(field, "2,5");
    expect([values.at(-1), (field as HTMLInputElement).value]).toEqual([2.5, "2,5"]);
    await user.type(field, " h");
    expect(values.at(-1)).toBeNaN();
    expect(field).toBeInvalid();
    expect(screen.getByText(NUMBER_HINT)).toBeVisible();
  });
});
