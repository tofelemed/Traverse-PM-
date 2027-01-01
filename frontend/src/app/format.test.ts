import { describe, expect, it } from "vitest";

import {
  formatDateTime,
  formatDay,
  formatLimit,
  momentAt,
  fromZoneInput,
  nameBeside,
  toZoneInput,
} from "./format";

describe("formatLimit", () => {
  it("writes a limit as an engineer would type it", () => {
    expect(formatLimit(20.98573444990002)).toBe("21.0");
    expect(formatLimit(26.232168062375024)).toBe("26.2");
    expect(formatLimit(4.3923)).toBe("4.39");
    expect(formatLimit(3)).toBe("3.0");
    expect(formatLimit(1234.5)).toBe("1,230");
    expect(formatLimit(null)).toBe("—");
  });
});

describe("times in the plant time zone", () => {
  const moment = new Date("2026-10-21T10:05:00Z");

  it("shows a moment in the zone it is given", () => {
    expect(formatDateTime(moment, "Asia/Dubai")).toBe("21 Oct 14:05");
    expect(formatDay(moment, "America/Chicago")).toBe("21 Oct");
    expect(toZoneInput(moment, "Asia/Dubai")).toBe("2026-10-21T14:05");
  });

  it("reads an input as a time in that zone, across a daylight-saving change too", () => {
    expect(fromZoneInput("2026-10-21T14:05", "Asia/Dubai").toISOString()).toBe(
      "2026-10-21T10:05:00.000Z",
    );
    // Berlin is UTC+2 until 25 Oct 2026, UTC+1 after
    expect(fromZoneInput("2026-10-24T12:00", "Europe/Berlin").toISOString()).toBe(
      "2026-10-24T10:00:00.000Z",
    );
    expect(fromZoneInput("2026-10-26T12:00", "Europe/Berlin").toISOString()).toBe(
      "2026-10-26T11:00:00.000Z",
    );
    for (const zone of ["Asia/Dubai", "Europe/Berlin", "America/New_York", "Asia/Kolkata"]) {
      expect(fromZoneInput(toZoneInput(moment, zone), zone).getTime()).toBe(moment.getTime());
    }
    expect(Number.isNaN(fromZoneInput("not a time").getTime())).toBe(true);
  });
});

describe("momentAt", () => {
  const at = (wall: string, zone: string) =>
    new Date(momentAt(Date.parse(`${wall}Z`), zone)).toISOString().slice(0, 16);

  it("takes the earlier moment of an hour that the clock shows twice", () => {
    expect(at("2026-10-25T01:30", "Europe/London")).toBe("2026-10-25T00:30");
    expect(at("2026-04-05T02:30", "Australia/Sydney")).toBe("2026-04-04T15:30");
  });

  it("moves a time that the clock skips past the change", () => {
    expect(at("2026-03-29T01:30", "Europe/London")).toBe("2026-03-29T01:30");
    expect(at("2026-10-04T02:30", "Australia/Sydney")).toBe("2026-10-03T16:30");
  });

  it("reads the hours beside a change with their own offset", () => {
    expect(at("2026-10-25T00:30", "Europe/London")).toBe("2026-10-24T23:30");
    expect(at("2026-10-25T02:30", "Europe/London")).toBe("2026-10-25T02:30");
  });
});

describe("nameBeside", () => {
  it("leaves the code out of a name shown next to it", () => {
    expect(nameBeside("K-101", "Syngas compressor K-101")).toBe("Syngas compressor");
    expect(nameBeside("K-101", "Syngas compressor K-1012")).toBe("Syngas compressor K-1012");
    expect(nameBeside("K-101", "K-101")).toBe("K-101");
  });
});
