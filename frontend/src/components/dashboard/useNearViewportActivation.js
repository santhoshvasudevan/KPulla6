import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Activate a dashboard panel when it approaches the viewport, or via explicit
 * activate() when IntersectionObserver is unavailable.
 *
 * Does not eagerly activate on mount when an observer is available.
 */
export function useNearViewportActivation({
  rootMargin = '160px 0px',
  disabled = false,
} = {}) {
  const ref = useRef(null);
  const [activated, setActivated] = useState(false);
  const [manualFallback, setManualFallback] = useState(false);

  useEffect(() => {
    if (disabled || activated) return undefined;
    const node = ref.current;
    if (!node) return undefined;

    if (typeof IntersectionObserver !== 'function') {
      setManualFallback(true);
      return undefined;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setActivated(true);
        }
      },
      { root: null, rootMargin, threshold: 0 }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [disabled, activated, rootMargin]);

  const activate = useCallback(() => {
    setActivated(true);
  }, []);

  return { ref, activated, manualFallback, activate };
}
