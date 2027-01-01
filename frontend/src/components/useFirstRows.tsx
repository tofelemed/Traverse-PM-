import { useState } from "react";

import { ShowMore } from "./ShowMore";

const STEP = 200;

/** The first rows of a list that is in the browser as a whole: drawing thousands of rows makes
 * the page slow to type in. A filter still searches all of them. */
export function useFirstRows<T>(rows: readonly T[], step = STEP) {
  const [limit, setLimit] = useState(step);
  return {
    shown: rows.slice(0, limit),
    more:
      rows.length > limit ? (
        <ShowMore shown={limit} of={rows.length} onClick={() => setLimit(limit + step)} />
      ) : null,
  };
}
