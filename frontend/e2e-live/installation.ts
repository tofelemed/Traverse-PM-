import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { chmodSync, copyFileSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

/** What the OT gateway calls the sensors of the demo plant's condensate pump, P-205. */
export const SOURCE = "gw-site-a-01";
export const TAGS = {
  current: "P205.II2053.PV",
  pressure: "P205.PI2051.PV",
  flow: "P205.FI2052.PV",
  bearing: "P205.TI2054.PV",
};
export type Reading = Record<keyof typeof TAGS, number>;

const DAY = 86_400_000;
const DEMO = resolve(import.meta.dirname, "../../data/demo/registry/registry.xlsx");
const COMPOSE = resolve(import.meta.dirname, "../../deploy/compose.yaml");

/** The pump at the load of this minute: its sensors follow the load, and scatter a little. */
export function healthy(at: number): Reading {
  const minute = at / 60_000;
  const load = Math.sin(minute / 110) + 0.4 * Math.sin(minute / 17);
  const scatter = (k: number) => Math.sin(minute * 12.9898 * k) * 0.5;
  return {
    current: 180 + 12 * load + scatter(1),
    pressure: 90 - 4 * load + 0.4 * scatter(2),
    flow: 210 + 20 * load + scatter(3),
    bearing: 62 + 3 * load + 0.5 * scatter(5),
  };
}

/**
 * An installation that runs, told what to do on its command line: the containers of
 * deploy/compose.yaml, or PMP_LIVE_COMMAND (a server started by hand).
 */
export class Installation {
  readonly name = `live-${Date.now().toString(36)}`;
  readonly password = randomUUID();
  key = "";
  private keyId = "";
  private readonly folder = mkdtempSync(join(tmpdir(), "pmp-live-"));

  constructor() {
    chmodSync(this.folder, 0o755); // the container's user reads it
  }

  /** The demo registry, three healthy days, a model on them in service, a user and a key. */
  async prepare() {
    const registry = join(this.folder, "registry.xlsx");
    copyFileSync(DEMO, registry);
    await this.pmp(["registry", "import", registry]);

    // Learnt from a time no earlier check sent its heat in, whatever day it ran.
    const now = Math.floor(Date.now() / 60_000) * 60_000;
    const day = (ago: number) => new Date(now - ago * DAY).toISOString();
    const lines = ["ts,tag,value"];
    for (const [from, to] of [
      [now - 40 * DAY, now - 37 * DAY],
      [now - DAY / 12, now],
    ] as const)
      for (let at = from; at < to; at += 60_000)
        for (const [sensor, value] of Object.entries(healthy(at)))
          lines.push(
            `${new Date(at).toISOString()},${TAGS[sensor as keyof Reading]},${value.toFixed(3)}`,
          );
    const history = join(this.folder, "history.csv");
    writeFileSync(history, lines.join("\n"));
    await this.pmp(["ingest", "backfill", history, "--source", SOURCE]);

    const models = mkdtempSync(join(this.folder, "models-"));
    chmodSync(models, 0o755);
    writeFileSync(
      join(models, "p205.json"),
      JSON.stringify({
        asset: "P-205",
        name: this.name,
        description: "The live check: an alert from the sensor to the screen",
        algorithm: "aakr",
        params: { seed: 42, cycle_s: 10 },
        sensors: Object.values(TAGS).map((tag) => ({ tag })),
        training_periods: [{ start: day(40), end: day(38) }],
        validation_period: { start: day(38), end: day(37) },
        mode_filters: [`${TAGS.current} > 90`],
        alert_rules: { di: { warning: 20, alert: 35, persistence_n: 2, persistence_m: 3 } },
      }),
    );
    await this.pmp(["demo", "models", models]);

    const role = ["--name", "Live check", "--role", "operator"];
    await this.pmp(["user", "create", this.name, ...role], `${this.password}\n${this.password}\n`);
    const issued = await this.pmp(["apikey", "create", "--name", this.name, "--scope", "ingest"]);
    this.key = /^pmp_[\w-]+$/m.exec(issued)?.[0] ?? "";
    this.keyId = /^Key (\d+)/m.exec(issued)?.[1] ?? "";
  }

  /** Nothing that could sign in or score is left behind; the demo plant and its history are. */
  async leave() {
    await this.pmp(["model", "retire", "P-205", this.name]);
    await this.pmp(["user", "deactivate", this.name]);
    await this.pmp(["apikey", "revoke", this.keyId]);
  }

  private pmp(args: string[], input = ""): Promise<string> {
    const [program = "", ...before] = process.env.PMP_LIVE_COMMAND?.split(" ") ?? [
      ...["docker", "compose", "-f", COMPOSE, "run", "--rm", "--no-deps", "-T"],
      ...["--volume", `${this.folder}:${this.folder}:ro`, "web"],
    ];
    return new Promise((done, failed) => {
      // Without a terminal of its own the program reads a password from its input.
      const child = spawn(program, [...before, ...args], { detached: true });
      let said = "";
      child.stdout.on("data", (text) => (said += String(text)));
      child.stderr.on("data", (text) => (said += String(text)));
      child.on("error", failed);
      child.on("close", (code) =>
        code === 0 ? done(said) : failed(new Error(`pmp ${args.join(" ")}: ${said}`)),
      );
      child.stdin.end(input);
    });
  }
}
