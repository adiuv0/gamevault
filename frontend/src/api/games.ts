import { api, tokenQs } from './client';
import type { Game } from '@/lib/types';

/** Pass the game's updated_at so a replaced cover isn't served from a day-long cache. */
export function getCoverUrl(gameId: number, version?: string): string {
  return `/api/games/${gameId}/cover${tokenQs(version)}`;
}

export async function listGames(sort = 'name'): Promise<{ games: Game[]; total: number }> {
  return api.get(`/games?sort=${sort}`);
}

export async function getGame(id: number): Promise<Game> {
  return api.get(`/games/${id}`);
}

/** A game that was deleted comes back from the trash, with `restored_captures` set. */
export async function createGame(
  data: { name: string; steam_app_id?: number },
): Promise<Game & { restored_captures?: number }> {
  return api.post('/games', data);
}

export async function updateGame(id: number, data: Partial<Game>): Promise<Game> {
  return api.put(`/games/${id}`, data);
}

export async function deleteGame(id: number): Promise<{ game_name: string; deleted_captures: number; trash_ids: number[] }> {
  return api.delete(`/games/${id}`);
}

export async function refreshGameMetadata(id: number): Promise<Game> {
  return api.post(`/games/${id}/refresh-metadata`);
}

export async function cleanupEmptyGames(): Promise<{ deleted_count: number; deleted_games: string[] }> {
  return api.post('/games/cleanup-empty');
}

export interface MergeResult {
  moved: number;
  had_collisions: number;
  source_id: number;
  target_id: number;
  target_name: string;
}

export async function mergeGameInto(sourceId: number, targetId: number): Promise<MergeResult> {
  return api.post(`/games/${sourceId}/merge`, { target_id: targetId });
}
