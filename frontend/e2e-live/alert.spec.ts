import { expect, test } from "@playwright/test";

import type { Alert } from "../src/api/types";
import { Installation, type Reading, SOURCE, TAGS, healthy } from "./installation";

const WITHIN = 180_000; // from the first sample to the alert
const HEATING = 10; // degrees warmer with every reading, up to 40

test("a bearing that heats up is an alert within three minutes, seen and acknowledged in the browser", async ({
  page,
  request,
}) => {
  const installation = new Installation();
  await installation.prepare();

  let warmer = 0;
  const send = async () => {
    const now = new Date();
    warmer = Math.min(40, warmer + HEATING);
    const reading: Reading = healthy(now.getTime());
    reading.bearing += warmer;
    const sent = await request.post("/api/v1/ingest/samples", {
      headers: { Authorization: `ApiKey ${installation.key}` },
      data: {
        source: SOURCE,
        samples: Object.entries(reading).map(([sensor, v]) => ({
          tag: TAGS[sensor as keyof Reading],
          ts: now.toISOString(),
          v,
          q: 192,
        })),
      },
    });
    expect(sent.status(), await sent.text()).toBe(202);
  };

  try {
    const started = Date.now();
    await send();
    const gateway = setInterval(() => void send().catch(() => {}), 5_000);
    try {
      const token = await request.post("/api/v1/auth/token", {
        data: { username: installation.name, password: installation.password },
      });
      const { access_token } = (await token.json()) as { access_token: string };
      const mine = async () => {
        const answer = await request.get("/api/v1/alerts?severity=Alert&limit=100", {
          headers: { Authorization: `Bearer ${access_token}` },
        });
        const { items } = (await answer.json()) as { items: Alert[] };
        return items.find((alert) => alert.model === installation.name);
      };
      await expect.poll(mine, { timeout: WITHIN, intervals: [2_000] }).toBeTruthy();
      console.log(`The alert was in the API after ${(Date.now() - started) / 1000} s`);
      expect((await mine())?.state).toBe("Active-Unacknowledged");

      const complaints: string[] = [];
      page.on("pageerror", (error) => complaints.push(error.message));
      page.on("console", (message) => {
        // Before the sign-in the page asks who is there, and is told: nobody.
        if (message.type() === "error" && !message.text().includes("401"))
          complaints.push(message.text());
      });
      const front = await page.goto("/alerts");
      expect(front?.headers()["content-security-policy"]).toContain("script-src 'self'");
      await page.getByLabel("User name or e-mail").fill(installation.name);
      await page.getByLabel("Password", { exact: true }).fill(installation.password);
      await page.getByRole("button", { name: "Sign in" }).click();

      const queue = page.getByRole("region", { name: "Alert queue" });
      const row = queue.getByRole("row").filter({ hasText: "P-205" });
      await row.getByRole("checkbox").check();
      await page.getByRole("button", { name: "Acknowledge", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: /^Acknowledge \d+ alert/ });
      await dialog.getByLabel(/Comment/).fill("Bearing temperature checked on site");
      await dialog.getByRole("button", { name: "Acknowledge" }).click();
      await expect(dialog).toBeHidden();
      await expect(row).toContainText("Acknowledged");
      expect((await mine())?.state).toBe("Active-Acknowledged");

      await row.getByRole("link", { name: "P-205" }).click();
      await expect(
        page.getByRole("heading", { level: 1, name: "Condensate pump P-205" }),
      ).toBeVisible();
      await expect(page.getByRole("img", { name: /^Deviation Index, last/ })).toBeVisible();
      await expect(
        page.getByRole("img", { name: /P205\.TI2054\.PV actual and predicted/ }),
      ).toBeVisible();
      expect(complaints, "what the browser complained about").toEqual([]);
    } finally {
      clearInterval(gateway);
      warmer = -HEATING;
      await send(); // the pump is left healthy
    }
  } finally {
    await installation.leave();
  }
});
