import { useEffect, useRef } from 'react';
import { create } from 'zustand';
import { restoreFromTrash, type RestoreResult } from '@/api/trash';
import { countOf, restoredMessage } from '@/lib/trash';

export interface Notice {
  id: number;
  text: string;
  /** What Undo brings back. */
  trashIds?: number[];
  /** The delete took a whole game: after Undo, offer to open it. */
  wholeGame?: boolean;
  /** A page worth opening from the message. */
  link?: { to: string; label: string };
  failed?: boolean;
}

interface NoticeState {
  notice: Notice | null;
  undoing: boolean;
  /** Goes up whenever something comes back from the trash. */
  restored: number;
  show: (notice: Omit<Notice, 'id'>) => void;
  dismiss: () => void;
  undo: () => Promise<void>;
  /** Something came back: tell the person, and the pages showing old lists. */
  announceRestored: (results: RestoreResult[], withLink?: boolean) => void;
}

let lastId = 0;

export const useNoticeStore = create<NoticeState>((set, get) => ({
  notice: null,
  undoing: false,
  restored: 0,

  show: (notice) => set({ notice: { ...notice, id: ++lastId } }),
  dismiss: () => set({ notice: null }),

  undo: async () => {
    const { notice, undoing, announceRestored } = get();
    if (!notice?.trashIds || undoing) return;
    set({ undoing: true });
    try {
      const results: RestoreResult[] = [];
      for (const id of notice.trashIds) results.push(await restoreFromTrash(id));
      announceRestored(results, notice.wholeGame);
    } catch (error) {
      set({
        notice: {
          id: ++lastId,
          text: error instanceof Error ? error.message : "Couldn't bring it back",
          link: { to: '/trash', label: 'Open the trash' },
          failed: true,
        },
      });
    } finally {
      set({ undoing: false });
    }
  },

  announceRestored: (results, withLink = false) => set((state) => ({
    restored: state.restored + 1,
    notice: {
      id: ++lastId,
      text: restoredMessage(results),
      link: withLink && results.length === 1
        ? { to: `/games/${results[0].game_id}`, label: 'Open the game' }
        : undefined,
    },
  })),
}));

/** The person added a game that was in the trash, and it came back with its captures. */
export function announceReadded(game: { id: number; name: string; restored_captures?: number }) {
  useNoticeStore.getState().show({
    text: `${game.name} was in the trash. It's back with ${countOf(game.restored_captures ?? 0, 'capture')}.`,
    link: { to: `/games/${game.id}`, label: 'Open the game' },
  });
}

/** Runs `refresh` after an undo, so a page doesn't keep showing its old list. */
export function useAfterRestore(refresh: () => void) {
  const latest = useRef(refresh);
  useEffect(() => {
    latest.current = refresh;
  }, [refresh]);
  useEffect(() => useNoticeStore.subscribe((state, previous) => {
    if (state.restored !== previous.restored) latest.current();
  }), []);
}
