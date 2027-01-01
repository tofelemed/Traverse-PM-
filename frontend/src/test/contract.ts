import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import Ajv from "ajv";

/**
 * The stand-in servers of the unit tests and the browser journeys against the API's own
 * description (docs/openapi.json, renewed by `make openapi`): an answer the server would never
 * give, or a request it would refuse, fails the test that uses it (TEST-11).
 */
type Json = Record<string, unknown>;
interface Operation {
  parameters?: { name: string; in: string }[];
  requestBody?: { content: Json };
  responses: Record<string, { content?: Record<string, { schema?: Json }> }>;
}

const DOCUMENT = JSON.parse(
  readFileSync(resolve(import.meta.dirname, "../../../docs/openapi.json"), "utf8"),
) as { paths: Record<string, Record<string, Operation>>; components: { schemas: Json } };

/** A field the description does not have is as wrong as one that is missing. */
function close(schema: unknown): void {
  if (Array.isArray(schema)) return schema.forEach(close);
  if (typeof schema !== "object" || schema === null) return;
  const found = schema as Json;
  if (found.type === "object" && found.properties) found.additionalProperties ??= false;
  Object.values(found).forEach(close);
}
close(DOCUMENT.components.schemas);

const ajv = new Ajv({ allErrors: true, unknownFormats: "ignore", logger: false });
ajv.addSchema(DOCUMENT, "api");

const PATHS = Object.keys(DOCUMENT.paths)
  .map((template) => ({
    template,
    parameters: template.split("{").length - 1,
    fits: new RegExp(`^${template.replace(/\{[^}]+\}/g, "[^/]+")}$`),
  }))
  // "/cases/totals" before "/cases/{case_id}"
  .sort((a, b) => a.parameters - b.parameters);

const pointer = (...parts: string[]) =>
  `api#/${parts.map((p) => encodeURIComponent(p.replaceAll("~", "~0").replaceAll("/", "~1"))).join("/")}`;

function differences(ref: string, value: unknown): string[] {
  const valid = ajv.validate({ $ref: ref }, value);
  if (valid) return [];
  const errors = ajv.errors ?? [];
  // Of a value that may be null, "should be null" says nothing.
  const telling = errors.filter((e) => e.keyword !== "anyOf" && e.message !== "should be null");
  return (telling.length ? telling : errors).slice(0, 8).map((e) => {
    const extra = (e.params as { additionalProperty?: string }).additionalProperty;
    return `${e.dataPath || "the body"} ${e.message}${extra ? ` (${extra})` : ""}`;
  });
}

export interface Exchange {
  method: string;
  /** Without "/api/v1". */
  path: string;
  query: URLSearchParams;
  sent?: unknown;
  status: number;
  /** As the page reads it: JSON, or undefined for an answer without a body. */
  answer: unknown;
}

/** What the real API would do differently. */
export function offContract(x: Exchange): string[] {
  const full = `/api/v1${x.path}`;
  const method = x.method.toLowerCase();
  const path = PATHS.find((p) => p.fits.test(full) && DOCUMENT.paths[p.template]![method]);
  const name = `${x.method} ${x.path}`;
  if (!path) return [`${name}: the API has no such operation`];
  const operation = DOCUMENT.paths[path.template]![method]!;
  const at = ["paths", path.template, method];

  const known = (operation.parameters ?? []).filter((p) => p.in === "query").map((p) => p.name);
  const found = [...new Set(x.query.keys())]
    .filter((key) => !known.includes(key))
    .map((key) => `${name}: the API does not know the parameter "${key}"`);

  const refused = x.status >= 400;
  if (!refused && x.sent !== undefined && operation.requestBody?.content["application/json"]) {
    const ref = pointer(...at, "requestBody", "content", "application/json", "schema");
    found.push(...differences(ref, x.sent).map((d) => `${name} is sent: ${d}`));
  }

  const status = refused ? "default" : String(x.status);
  const response = operation.responses[status];
  if (!response) return [...found, `${name}: the API does not answer ${x.status}`];
  const type = refused ? "application/problem+json" : "application/json";
  if (response.content?.[type]?.schema) {
    const ref = pointer(...at, "responses", status, "content", type, "schema");
    found.push(...differences(ref, x.answer).map((d) => `${name} answers ${x.status}: ${d}`));
  }
  return found;
}
