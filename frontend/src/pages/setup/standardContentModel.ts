import { useQuery } from "@tanstack/react-query";

import { type ContentItem, fetchStandardContent } from "../../api/standardContent";

export function useStandardContent(enabled = true) {
  return useQuery({
    queryKey: ["standard-content"],
    queryFn: ({ signal }) => fetchStandardContent(signal),
    enabled,
  });
}

/** What waits for a model engineer's decision. */
export const waitingContent = (items: ContentItem[]) =>
  items.filter((i) => i.state === "new" || i.state === "update" || i.state === "changed");
