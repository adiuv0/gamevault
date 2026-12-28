import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { usePreloadImages } from './usePreloadImages';
import type { PublicScreenshot, ScreenshotListItem } from '@/lib/types';

interface Options<T extends PublicScreenshot> {
  captureId: number;
  /** Capture ids in viewing order. */
  order: number[];
  /** Captures there are in all, when `order` holds only the ones loaded so far. */
  total?: number;
  /** Called near the end of `order` while more exist. */
  onNearEnd?: () => void;
  /** Captures the page already has, shown without waiting for a request. */
  items: ScreenshotListItem[];
  fetchDetails: (id: number) => Promise<T>;
  previewUrl: (id: number, mediaVersion?: string) => string;
}

/** What both viewers share: the open capture, its files, and the ones next to it. */
export function useViewerCapture<T extends PublicScreenshot>({
  captureId, order, total, onNearEnd, items, fetchDetails, previewUrl,
}: Options<T>) {
  const [detailsById, setDetailsById] = useState<Record<number, T>>({});
  const [errorId, setErrorId] = useState<number | null>(null);
  const requested = useRef(new Set<number>());
  const mounted = useRef(false);
  const currentId = useRef(captureId);

  const itemsById = useMemo(() => new Map(items.map((item) => [item.id, item])), [items]);
  const details = detailsById[captureId] as T | undefined;
  // The address may name any file of a capture; the order lists its main one.
  const shownId = details?.id ?? captureId;
  const index = order.indexOf(shownId);
  const prevId = index > 0 ? order[index - 1] : null;
  const nextId = index >= 0 && index < order.length - 1 ? order[index + 1] : null;
  const count = Math.max(total ?? 0, order.length);
  const moreToLoad = count > order.length;

  const known = (id: number | null): ScreenshotListItem | undefined => (
    id === null ? undefined : itemsById.get(id) ?? detailsById[id]
  );
  const item = known(shownId);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // Neighbours too, so stepping shows the next capture at once.
  useEffect(() => {
    currentId.current = captureId;
    for (const id of [captureId, nextId, prevId]) {
      if (id === null || detailsById[id] || requested.current.has(id)) continue;
      requested.current.add(id);
      fetchDetails(id)
        .then((result) => {
          if (!mounted.current) return;
          setDetailsById((current) => ({ ...current, [id]: result, [result.id]: result }));
          setErrorId((current) => (current === id ? null : current));
        })
        .catch(() => {
          if (mounted.current && currentId.current === id) setErrorId(id);
        })
        .finally(() => requested.current.delete(id));
    }
  }, [captureId, detailsById, fetchDetails, nextId, prevId]);

  useEffect(() => {
    if (moreToLoad && index >= order.length - 5) onNearEnd?.();
  }, [index, moreToLoad, onNearEnd, order.length]);

  const next = known(nextId);
  const prev = known(prevId);
  usePreloadImages([
    next && previewUrl(next.id, next.media_version),
    prev && previewUrl(prev.id, prev.media_version),
  ]);

  const patch = useCallback((id: number, change: Partial<T>) => {
    setDetailsById((current) => (
      current[id] ? { ...current, [id]: { ...current[id], ...change } } : current
    ));
  }, []);

  /** Ask again for a capture whose files changed, or for all of them. */
  const forget = useCallback((id?: number) => {
    setDetailsById((current) => {
      if (id === undefined) return {};
      return Object.fromEntries(
        Object.entries(current).filter(([key, value]) => Number(key) !== id && value.id !== id),
      );
    });
  }, []);

  return {
    item,
    details,
    detailError: errorId === captureId,
    index,
    count,
    prevId,
    nextId,
    /** At the last loaded capture, waiting for the next page. */
    loadingNext: nextId === null && index >= 0 && moreToLoad,
    patch,
    forget,
  };
}
