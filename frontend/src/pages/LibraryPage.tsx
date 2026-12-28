import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2, Plus, Loader2, RefreshCw, CheckCircle2, AlertCircle, Trash2 } from 'lucide-react';
import { EmptyState } from '@/components/shared/EmptyState';
import { LoadingSpinner } from '@/components/shared/LoadingSpinner';
import { GameGrid } from '@/components/games/GameGrid';
import { GameList } from '@/components/games/GameList';
import { RecentShelf } from '@/components/games/RecentShelf';
import { useViewStore } from '@/stores/viewStore';
import { listGames, createGame, cleanupEmptyGames } from '@/api/games';
import { announceReadded, useAfterRestore } from '@/stores/noticeStore';
import { fetchAllMetadata } from '@/api/metadata';
import type { Game, SortOption } from '@/lib/types';

export function LibraryPage() {
  const { viewMode, sortBy, setSortBy } = useViewStore();
  const [games, setGames] = useState<Game[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [newGameName, setNewGameName] = useState('');
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [fixingMeta, setFixingMeta] = useState(false);
  const [metaResult, setMetaResult] = useState<string | null>(null);
  const [metaFailed, setMetaFailed] = useState(false);
  const [cleaningUp, setCleaningUp] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const metaResultTimer = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => () => clearTimeout(metaResultTimer.current), []);

  // One timer for the banner, so an older message's timeout can't clear a newer one.
  const hideMetaResultAfter = (ms: number) => {
    clearTimeout(metaResultTimer.current);
    metaResultTimer.current = setTimeout(() => setMetaResult(null), ms);
  };

  const requestVersion = useRef(0);

  const fetchGames = useCallback(async () => {
    // With the grid kept on screen, rapid sort changes could otherwise land out of order.
    const version = ++requestVersion.current;
    try {
      setLoading(true);
      setError(null);
      const data = await listGames(sortBy);
      if (version !== requestVersion.current) return;
      setGames(data.games);
      setLoaded(true);
    } catch (err) {
      if (version !== requestVersion.current) return;
      setError(err instanceof Error ? err.message : 'Failed to load games');
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }, [sortBy]);

  useEffect(() => {
    void fetchGames();
  }, [fetchGames]);
  useAfterRestore(fetchGames);

  const handleCreateGame = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newGameName.trim()) return;

    try {
      setCreating(true);
      setCreateError(null);
      const game = await createGame({ name: newGameName.trim() });
      if (game.restored_captures) announceReadded(game);
      setNewGameName('');
      setShowCreateModal(false);
      await fetchGames();
    } catch (err) {
      // Shown in the dialog: a taken name shouldn't replace the whole library with an error page.
      setCreateError(err instanceof Error ? err.message : 'Failed to create game');
    } finally {
      setCreating(false);
    }
  };

  const handleFixMetadata = async () => {
    try {
      setFixingMeta(true);
      setMetaResult(null);
      setMetaFailed(false);
      const result = await fetchAllMetadata();
      const parts = [];
      if (result.updated > 0) parts.push(`${result.updated} updated`);
      if (result.skipped > 0) parts.push(`${result.skipped} already complete`);
      if (result.errors > 0) parts.push(`${result.errors} errors`);
      setMetaResult(parts.join(', ') || 'No games needed updating');
      // Refresh game list to show new names/covers
      await fetchGames();
    } catch (err) {
      setMetaFailed(true);
      setMetaResult(err instanceof Error ? err.message : 'Failed to fix metadata');
    } finally {
      setFixingMeta(false);
      hideMetaResultAfter(8000);
    }
  };

  const handleCleanupEmpty = async () => {
    const emptyGames = games.filter(g => (g.screenshot_count ?? 0) === 0);
    if (emptyGames.length === 0) {
      setMetaFailed(false);
      setMetaResult('No empty games to clean up');
      hideMetaResultAfter(4000);
      return;
    }
    if (!window.confirm(`Delete ${emptyGames.length} games with 0 screenshots?`)) return;

    try {
      setCleaningUp(true);
      setMetaResult(null);
      setMetaFailed(false);
      const result = await cleanupEmptyGames();
      setMetaResult(`Cleaned up ${result.deleted_count} empty games`);
      await fetchGames();
    } catch (err) {
      setMetaFailed(true);
      setMetaResult(err instanceof Error ? err.message : 'Cleanup failed');
    } finally {
      setCleaningUp(false);
      hideMetaResultAfter(8000);
    }
  };

  // Refreshes after a metadata fix or cleanup keep the grid on screen.
  if (loading && !loaded) {
    return (
      <div className="flex items-center justify-center py-24">
        <LoadingSpinner size="lg" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="text-center py-12">
        <p className="text-accent-danger mb-4">{error}</p>
        <button
          onClick={fetchGames}
          className="px-4 py-2 bg-bg-tertiary text-text-primary rounded-md text-sm hover:bg-bg-tertiary/80 transition-colors"
        >
          Retry
        </button>
      </div>
    );
  }

  return (
    <div>
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div className="flex items-center gap-3">
          <h1 className="display-title text-3xl sm:text-4xl text-text-primary">Library</h1>
          {games.length > 0 && (
            <span className="text-sm text-text-muted bg-bg-tertiary px-2 py-0.5 rounded-full">
              {games.length} {games.length === 1 ? 'game' : 'games'}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          {games.length > 1 && (
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortOption)}
              aria-label="Sort games"
              title="Sort games"
              className="px-2 py-1.5 bg-bg-secondary border border-border text-text-secondary rounded-md text-sm hover:border-accent-primary/50 focus:outline-none focus:border-accent-primary transition-colors"
            >
              <option value="name">Sort: Name</option>
              <option value="date">Sort: Latest screenshot</option>
              <option value="count">Sort: Most screenshots</option>
            </select>
          )}
          {games.some(g => (g.screenshot_count ?? 0) === 0) && (
            <button
              onClick={handleCleanupEmpty}
              disabled={cleaningUp}
              className="flex items-center gap-1.5 px-3 py-1.5 border border-accent-danger/30 text-accent-danger rounded-md text-sm hover:border-accent-danger/60 transition-colors disabled:opacity-50"
              title="Delete all games with 0 screenshots"
            >
              {cleaningUp ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Trash2 className="h-3.5 w-3.5" />
              )}
              {cleaningUp ? 'Cleaning...' : 'Clean Up Empty'}
            </button>
          )}
          <button
            onClick={handleFixMetadata}
            disabled={fixingMeta}
            className="flex items-center gap-1.5 px-3 py-1.5 border border-border text-text-secondary rounded-md text-sm hover:text-text-primary hover:border-accent-primary/50 transition-colors disabled:opacity-50"
            title="Fetch missing metadata (names, covers, descriptions) for all games"
          >
            {fixingMeta ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            {fixingMeta ? 'Fixing...' : 'Fix Metadata'}
          </button>
          <button
            onClick={() => { setCreateError(null); setShowCreateModal(true); }}
            className="flex items-center gap-2 px-3 py-1.5 bg-accent-primary text-on-accent rounded-md text-sm font-medium hover:bg-accent-primary/90 transition-colors"
          >
            <Plus className="h-4 w-4" />
            Add Game
          </button>
        </div>
      </div>

      {/* Metadata result toast */}
      {metaResult && (
        <div className="mb-4 flex items-center gap-2 px-3 py-2 bg-bg-secondary border border-border rounded-md text-sm text-text-secondary">
          {metaFailed ? (
            <AlertCircle className="h-4 w-4 text-accent-danger flex-shrink-0" />
          ) : (
            <CheckCircle2 className="h-4 w-4 text-accent-success flex-shrink-0" />
          )}
          {metaResult}
        </div>
      )}

      {/* Content */}
      {games.length === 0 ? (
        <EmptyState
          icon={<Gamepad2 className="h-12 w-12" />}
          title="No games yet"
          description="Upload screenshots or import from Steam to get started."
          action={
            <div className="flex gap-3">
              <Link
                to="/upload"
                className="px-4 py-2 bg-accent-primary text-on-accent rounded-md text-sm font-medium hover:bg-accent-primary/90 transition-colors no-underline"
              >
                Upload Screenshots
              </Link>
              <Link
                to="/import/steam"
                className="px-4 py-2 bg-bg-tertiary text-text-primary rounded-md text-sm font-medium hover:bg-bg-tertiary/80 transition-colors border border-border no-underline"
              >
                Import from Steam
              </Link>
            </div>
          }
        />
      ) : (
        <>
          {/* With only a handful of games the shelf would just repeat the wall below it. */}
          {games.length > 4 && <RecentShelf games={games} />}
          {games.length > 4 && <h2 className="shelf-label mb-3">All games</h2>}
          {viewMode === 'grid' ? <GameGrid games={games} /> : <GameList games={games} />}
        </>
      )}

      {/* Create Game Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center">
          <div
            className="absolute inset-0 bg-black/60 backdrop-blur-sm"
            onClick={() => setShowCreateModal(false)}
          />
          <div className="relative bg-bg-secondary border border-border rounded-lg p-6 w-full max-w-md shadow-xl">
            <h2 className="text-lg font-semibold text-text-primary mb-4">Add Game</h2>
            <form onSubmit={handleCreateGame}>
              <input
                type="text"
                value={newGameName}
                onChange={(e) => setNewGameName(e.target.value)}
                placeholder="Game name..."
                className="w-full px-3 py-2 bg-bg-primary border border-border rounded-md text-text-primary placeholder-text-muted focus:outline-none focus:border-accent-primary text-sm mb-4"
                autoFocus
              />
              {createError && (
                <p role="alert" className="text-sm text-accent-danger -mt-2 mb-4">{createError}</p>
              )}
              <div className="flex justify-end gap-3">
                <button
                  type="button"
                  onClick={() => setShowCreateModal(false)}
                  className="px-4 py-2 bg-bg-tertiary text-text-primary rounded-md text-sm hover:bg-bg-tertiary/80 transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!newGameName.trim() || creating}
                  className="px-4 py-2 bg-accent-primary text-on-accent rounded-md text-sm font-medium hover:bg-accent-primary/90 transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-2"
                >
                  {creating && <Loader2 className="h-3 w-3 animate-spin" />}
                  Create
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
