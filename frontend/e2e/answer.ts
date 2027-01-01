import { type Route, expect } from "@playwright/test";

import { offContract } from "../src/test/contract";

/** An answer of the stand-in server. One the API would not give fails the journey. */
export function json(route: Route, body: unknown, status = 200) {
  const request = route.request();
  const url = new URL(request.url());
  // What every refusal of the API carries; a journey names only what it is about.
  const answer =
    status >= 400 ? { type: "about:blank", code: "refused", status, ...(body as object) } : body;
  const wrong = offContract({
    method: request.method(),
    path: url.pathname.replace(/^\/api\/v1/, ""),
    query: url.searchParams,
    sent: request.headers()["content-type"]?.startsWith("application/json")
      ? (request.postDataJSON() as unknown)
      : undefined,
    status,
    answer: JSON.parse(JSON.stringify(answer)) as unknown,
  });
  expect.soft(wrong, "the stand-in server against docs/openapi.json").toEqual([]);
  return route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(answer),
  });
}
