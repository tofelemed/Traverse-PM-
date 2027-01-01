import { QueryCache, QueryClient } from "@tanstack/react-query";

import { ApiError, sessionEnded } from "../api/client";

export const ME_KEY = ["auth", "me"] as const;

/** A client error (4xx) will not change on retry; server and network errors may. */
function shouldRetry(failures: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failures < 2;
}

export function createQueryClient(): QueryClient {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      // Any read answered 401 means the session ended (idle timeout, sign-out elsewhere):
      // forget the user, and the route guard sends them to sign-in. While the page already
      // asks for the password, it stays, with what was typed on it.
      onError: (error) => {
        if (error instanceof ApiError && error.unauthenticated && !sessionEnded.get())
          client.setQueryData(ME_KEY, null);
      },
    }),
    defaultOptions: {
      // "always": a plant network without internet access makes some browsers report "offline",
      // and the requests would wait for ever.
      queries: {
        retry: shouldRetry,
        staleTime: 30_000,
        refetchOnWindowFocus: true,
        networkMode: "always",
      },
      mutations: { retry: false, networkMode: "always" },
    },
  });
  // Changed on the setup pages, which mark them stale: no need to read them at every return to
  // the window.
  for (const queryKey of [
    ["asset-types"],
    ["templates"],
    ["model-templates"],
    ["tags", "coverage"],
  ])
    client.setQueryDefaults(queryKey, { staleTime: 10 * 60_000 });
  return client;
}
