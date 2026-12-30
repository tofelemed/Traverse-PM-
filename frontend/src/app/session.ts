import { useQuery, useQueryClient } from "@tanstack/react-query";

import { fetchPlantTimeZone } from "../api/admin";
import { type User, fetchMe, signIn, signOut } from "../api/auth";
import { ME_KEY } from "./queryClient";
import { setDisplayTimeZone } from "./timeRange";

export const PLANT_ZONE_KEY = ["plant", "time-zone"] as const;

/** The plant time zone; every time on screen is shown in it once it has loaded. A failed
 * read leaves the browser's zone in use. */
export function usePlantTimeZone(enabled = true) {
  return useQuery({
    queryKey: PLANT_ZONE_KEY,
    queryFn: async ({ signal }) => {
      const zone = await fetchPlantTimeZone(signal);
      setDisplayTimeZone(zone);
      return zone;
    },
    enabled,
    staleTime: Infinity,
    retry: false,
  });
}

export function useMe() {
  return useQuery({
    queryKey: ME_KEY,
    queryFn: ({ signal }) => fetchMe(signal),
    staleTime: Infinity,
  });
}

export function useSignIn() {
  const client = useQueryClient();
  return async (username: string, password: string): Promise<User> => {
    const user = await signIn(username, password);
    client.clear();
    client.setQueryData(ME_KEY, user);
    return user;
  };
}

export function useSignOut() {
  const client = useQueryClient();
  return async (): Promise<void> => {
    try {
      await signOut();
    } finally {
      client.clear();
      setDisplayTimeZone(null);
      client.setQueryData(ME_KEY, null);
    }
  };
}
