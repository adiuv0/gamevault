import { api, tokenQs } from './client';

export interface TrashItem {
  id: number;
  /** A whole game, one or more captures, or one file of a capture that stayed. */
  kind: 'game' | 'captures' | 'file';
  game_id: number;
  game_name: string;
  deleted_at: string;
  expires_at: string;
  capture_count: number;
  file_count: number;
  size_bytes: number;
  /** Ids for `getTrashThumbUrl`, a few at most. */
  previews: number[];
}

export interface TrashCapture {
  capture_key: number;
  file_id: number;
  file_count: number;
  filename: string;
  taken_at: string | null;
}

export interface RestoreResult {
  game_id: number;
  game_name: string;
  restored_files: number;
  restored_captures: number;
  /** Files that had been added again already. */
  already_there: number;
  /** Files whose original isn't on disk; they stay in the trash. */
  missing_files: number;
}

export async function listTrash(): Promise<{ items: TrashItem[]; keep_days: number }> {
  return api.get('/trash');
}

export async function listTrashCaptures(id: number, offset = 0, limit = 60): Promise<{ captures: TrashCapture[] }> {
  return api.get(`/trash/${id}/captures?offset=${offset}&limit=${limit}`);
}

export function getTrashThumbUrl(fileId: number): string {
  return `/api/trash/files/${fileId}/thumb${tokenQs()}`;
}

/** Bring back everything in one delete, or only the captures given. */
export async function restoreFromTrash(id: number, captures?: number[]): Promise<RestoreResult> {
  return api.post(`/trash/${id}/restore`, captures ? { captures } : undefined);
}

export async function deleteFromTrash(id: number): Promise<{ deleted: number; removed_from_disk: number }> {
  return api.delete(`/trash/${id}`);
}

export async function emptyTrash(): Promise<{ deleted: number; removed_from_disk: number }> {
  return api.delete('/trash');
}
