import { useLayoutEffect, useRef, type RefObject } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

const byEntry = new Map<string, number>();
const byPath = new Map<string, number>();
const GIVE_UP_MS = 5000;

/** Pass as a link's state to return to where that page was last scrolled. */
export const RESTORE_SCROLL = { restoreScroll: true };

/**
 * Browsers restore scrolling for the window only, and only if the content is
 * already there. Pages here load their content first, and the app scrolls inside
 * <main>. So: Back and Forward return to the old position as soon as the page is
 * tall enough, and a newly opened page starts at the top.
 */
export function useScrollRestoration(scrollerRef?: RefObject<HTMLElement | null>) {
  const location = useLocation();
  const navigationType = useNavigationType();
  const lastPath = useRef<string | null>(null);

  useLayoutEffect(() => {
    const scroller = scrollerRef ? scrollerRef.current : document.scrollingElement;
    if (!scroller) return;
    const { key, pathname } = location;
    const samePage = lastPath.current === pathname;
    lastPath.current = pathname;

    let target = 0;
    if (samePage) {
      // Only the query changed, such as opening the viewer: stay put.
      byEntry.set(key, scroller.scrollTop);
    } else {
      if (navigationType === 'POP') target = byEntry.get(key) ?? 0;
      else if (location.state?.restoreScroll) target = byPath.get(pathname) ?? 0;
      if (!target) scroller.scrollTo(0, 0);
    }

    let restoring = target > 0;
    let frame = 0;
    let steady = 0;
    const giveUpAt = performance.now() + GIVE_UP_MS;
    const stop = () => {
      restoring = false;
      cancelAnimationFrame(frame);
    };
    const step = () => {
      scroller.scrollTo(0, target);
      steady = Math.abs(scroller.scrollTop - target) <= 2 ? steady + 1 : 0;
      if (steady >= 5 || performance.now() > giveUpAt) stop();
      else frame = requestAnimationFrame(step);
    };
    if (restoring) step();

    const save = () => {
      if (restoring) return;
      byEntry.set(key, scroller.scrollTop);
      byPath.set(pathname, scroller.scrollTop);
    };
    const source = scrollerRef ? scroller : window;
    source.addEventListener('scroll', save, { passive: true });
    // The moment someone scrolls or types, the position is theirs.
    const inputs = ['wheel', 'touchstart', 'pointerdown', 'keydown'] as const;
    for (const name of inputs) window.addEventListener(name, stop, { passive: true });
    return () => {
      stop();
      source.removeEventListener('scroll', save);
      for (const name of inputs) window.removeEventListener(name, stop);
    };
  }, [location, navigationType, scrollerRef]);
}
