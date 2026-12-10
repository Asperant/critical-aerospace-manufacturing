import { useCallback, useSyncExternalStore } from "react";

import { isExpired } from "./planReviewViewModel";

// Short steps rather than one long timeout: a suspended machine or a corrected
// clock is noticed within a second, and no delay can overflow setTimeout.
const CHECK_MS = 1000;

/**
 * Whether the plan has expired, re-rendering when the wall clock reaches
 * `validUntil`. `at` pins the clock for deterministic rendering.
 */
export function useExpired(validUntil: string, at?: Date): boolean {
  const fixed = at?.getTime();
  const subscribe = useCallback(
    (changed: () => void) => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const arm = () => {
        const left = Date.parse(validUntil) - Date.now();
        if (!(left > 0)) return;
        timer = setTimeout(
          () => {
            changed();
            arm();
          },
          Math.min(left, CHECK_MS),
        );
      };
      if (fixed === undefined) arm();
      return () => clearTimeout(timer);
    },
    [validUntil, fixed],
  );
  return useSyncExternalStore(subscribe, () =>
    isExpired(validUntil, fixed ?? Date.now()),
  );
}
