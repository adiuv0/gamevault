import { useCallback, useEffect, useState } from 'react';
import { useAfterRestore } from '@/stores/noticeStore';
import type { CaptureOrder } from '@/lib/types';

interface Loaded extends CaptureOrder {
  sort: string;
  /** The id asked about: any file of a capture, while `ids` has each one's main file. */
  askedFor: number;
}

/**
 * Every capture of the open capture's game, in viewing order. The grid only holds
 * the pages scrolled to so far; with this the viewer reaches all of them.
 */
export function useCaptureOrder(
  captureId: number | null,
  sort: string,
  fetchOrder: (id: number, sort: string) => Promise<CaptureOrder>,
) {
  const [order, setOrder] = useState<Loaded | null>(null);
  const known = captureId !== null && order?.sort === sort
    && (order.ids.includes(captureId) || order.askedFor === captureId);

  useEffect(() => {
    if (captureId === null || known) return;
    let cancelled = false;
    fetchOrder(captureId, sort)
      .then((result) => {
        if (!cancelled) setOrder({ ...result, sort, askedFor: captureId });
      })
      .catch(() => undefined); // The viewer still works with the captures already loaded.
    return () => {
      cancelled = true;
    };
  }, [captureId, fetchOrder, known, sort]);

  // Forget it once the viewer closes: captures may be added before it opens again.
  const isOpen = captureId !== null;
  useEffect(() => {
    if (!isOpen) return;
    return () => setOrder(null);
  }, [isOpen]);

  // An undo puts captures back in between: ask for the order again.
  useAfterRestore(() => setOrder(null));

  /** After a delete: drop the capture, or put the file that now stands for it in its place. */
  const replace = useCallback((id: number, replacement: number | null) => {
    setOrder((current) => current && {
      ...current,
      ids: replacement === null
        ? current.ids.filter((item) => item !== id)
        : current.ids.map((item) => (item === id ? replacement : item)),
    });
  }, []);

  return { order: known ? order : null, replace };
}

/** Where the viewer goes when `id` is deleted: the next capture, else the one before. */
export function neighbourOf(ids: number[], id: number): number | null {
  const index = ids.indexOf(id);
  if (index < 0) return null;
  return ids[index + 1] ?? ids[index - 1] ?? null;
}
