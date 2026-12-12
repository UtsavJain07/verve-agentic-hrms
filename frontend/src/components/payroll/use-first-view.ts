"use client";

import { useEffect, useRef, useState, type RefObject } from "react";

/**
 * Whether the element has been on screen at least once. Charts draw in on
 * their first view, not while they wait below the fold, and never again
 * after that (a refetch does not replay them).
 */
export function useFirstView<T extends Element>(): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(false);

  useEffect(() => {
    const element = ref.current;
    if (seen || element === null) {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setSeen(true);
          observer.disconnect();
        }
      },
      { threshold: 0.2 },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [seen]);

  return [ref, seen];
}
