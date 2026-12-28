import type { RestoreResult } from '@/api/trash';

/** How long the server keeps a delete (backend `trash_service.KEEP_DAYS`). */
export const TRASH_DAYS = 30;

export function countOf(count: number, noun: string): string {
  return `${count.toLocaleString()} ${noun}${count === 1 ? '' : 's'}`;
}

/** "3 captures are back in Portal 2." */
export function restoredMessage(results: RestoreResult[]): string {
  const captures = results.reduce((sum, result) => sum + result.restored_captures, 0);
  const missing = results.reduce((sum, result) => sum + result.missing_files, 0);
  const game = results.length === 1 ? results[0].game_name : null;
  let text: string;
  if (captures === 0) text = game ? `${game} is back.` : 'Everything is back.';
  else text = `${countOf(captures, 'capture')} ${captures === 1 ? 'is' : 'are'} back${game ? ` in ${game}` : ''}.`;
  if (missing > 0) {
    text += ` ${countOf(missing, 'file')} stayed in the trash because the original isn't in the library folder.`;
  }
  return text;
}

/** Whole days until `expiresAt`, never less than zero. */
export function daysLeft(expiresAt: string, now = Date.now()): number {
  return Math.max(0, Math.ceil((new Date(expiresAt).getTime() - now) / 86_400_000));
}
