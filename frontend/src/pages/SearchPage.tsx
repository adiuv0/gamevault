import { useCallback, useMemo, useState, useEffect, useRef, type MouseEvent } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import { Search, Filter, Heart, MessageSquare, X, Loader2, Image } from 'lucide-react';
import { LoadingSpinner } from '@/components/shared/LoadingSpinner';
import { EmptyState } from '@/components/shared/EmptyState';
import { search } from '@/api/search';
import { listGames } from '@/api/games';
import { ScreenshotViewer } from '@/components/screenshots/ScreenshotViewer';
import { getThumbnailUrl, type DeleteResult } from '@/api/screenshots';
import { neighbourOf } from '@/hooks/useCaptureOrder';
import { useCaptureParam } from '@/hooks/useCaptureParam';
import { formatDate } from '@/lib/formatters';
import { useAfterRestore } from '@/stores/noticeStore';
import type { SearchResult } from '@/api/search';
import type { Game, ScreenshotListItem } from '@/lib/types';

export function SearchPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const query = searchParams.get('q') || '';

  const [results, setResults] = useState<SearchResult[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [page, setPage] = useState(1);

  // Filters
  const [showFilters, setShowFilters] = useState(false);
  const [selectedGameId, setSelectedGameId] = useState<number | null>(null);
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const [sortBy, setSortBy] = useState<string>('relevance');

  // Game list for filter dropdown
  const [games, setGames] = useState<Game[]>([]);

  // Each filter change starts a new search; only the newest response may land,
  // and "Load more" only appends to results from the same filters.
  const requestVersion = useRef(0);

  const performSearch = useCallback(async (pageNum: number) => {
    const version = pageNum === 1 ? ++requestVersion.current : requestVersion.current;
    try {
      setLoading(true);
      const data = await search({
        q: query,
        game_id: selectedGameId || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        favorites_only: favoritesOnly || undefined,
        sort: sortBy,
        page: pageNum,
        limit: 50,
      });
      if (version !== requestVersion.current) return;
      if (pageNum === 1) {
        setResults(data.results);
      } else {
        setResults((prev) => {
          const shown = new Set(prev.map((result) => result.screenshot_id));
          return [...prev, ...data.results.filter((result) => !shown.has(result.screenshot_id))];
        });
      }
      setTotal(data.total);
      setHasMore(data.has_more);
      setPage(pageNum);
    } catch {
      // ignore
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }, [dateFrom, dateTo, favoritesOnly, query, selectedGameId, sortBy]);

  useEffect(() => {
    let cancelled = false;
    listGames('name')
      .then((data) => {
        if (!cancelled) setGames(data.games);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  // Filters work without text too (favorites, one game, a date range).
  const hasActiveFilters = !!(selectedGameId || dateFrom || dateTo || favoritesOnly);

  useEffect(() => {
    if (query || hasActiveFilters) {
      void performSearch(1);
    } else {
      requestVersion.current += 1;
      setResults([]);
      setTotal(0);
    }
  }, [query, hasActiveFilters, performSearch]);

  // The viewer opens on top of the results and steps through them.
  const { captureId, open: openCapture, show: showCapture, close: closeViewer } = useCaptureParam();
  const resultIds = useMemo(() => results.map((result) => result.screenshot_id), [results]);
  const viewerItems = useMemo<ScreenshotListItem[]>(() => results.map((result) => ({
    id: result.screenshot_id,
    game_id: result.game_id,
    filename: result.filename,
    media_version: result.media_version ?? '',
    taken_at: result.taken_at,
    uploaded_at: result.uploaded_at,
    is_favorite: Boolean(result.is_favorite),
    has_annotation: Boolean(result.has_annotation),
    variant_count: 1,
  })), [results]);
  const viewedResult = results.find((result) => result.screenshot_id === captureId);
  const loadMoreResults = useCallback(() => {
    if (hasMore && !loading) void performSearch(page + 1);
  }, [hasMore, loading, page, performSearch]);

  useAfterRestore(() => {
    if (query || hasActiveFilters) void performSearch(1);
  });

  const updateResult = (id: number, change: Partial<SearchResult>) => {
    setResults((current) => current.map((result) => (
      result.screenshot_id === id ? { ...result, ...change } : result
    )));
  };

  const handleViewerDeleted = (id: number, result: DeleteResult) => {
    if (result.deleted_captures === 0) {
      const remaining = result.remaining_id ?? id;
      if (remaining === id) return;
      updateResult(id, { screenshot_id: remaining, media_version: undefined });
      showCapture(remaining);
      return;
    }
    const nextId = neighbourOf(resultIds, id);
    if (nextId === null) closeViewer();
    else showCapture(nextId);
    setResults((current) => current.filter((item) => item.screenshot_id !== id));
    setTotal((current) => Math.max(0, current - 1));
    // Later results moved up by one: read the last page again, so none is skipped.
    setPage((current) => Math.max(0, current - 1));
  };

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const formData = new FormData(e.target as HTMLFormElement);
    const q = (formData.get('q') as string || '').trim();
    setSearchParams(q ? { q } : {});
  };

  const clearFilters = () => {
    setSelectedGameId(null);
    setDateFrom('');
    setDateTo('');
    setFavoritesOnly(false);
    setSortBy('relevance');
  };

  return (
    <div>
      {/* Search header */}
      <div className="mb-6">
        <form onSubmit={handleSearchSubmit} className="mb-4">
          <div className="relative max-w-2xl">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-5 w-5 text-text-muted" />
            <input
              type="text"
              name="q"
              key={query}
              defaultValue={query}
              placeholder="Search screenshots and annotations..."
              className="w-full pl-11 pr-4 py-2.5 bg-bg-secondary border border-border rounded-lg text-text-primary placeholder-text-muted focus:outline-none focus:border-accent-primary text-sm"
              autoFocus
            />
          </div>
        </form>

        {/* Filter toggle + sort */}
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <button
              onClick={() => setShowFilters(!showFilters)}
              className={`flex items-center gap-2 px-3 py-1.5 text-sm rounded-md border transition-colors ${
                showFilters || hasActiveFilters
                  ? 'border-accent-primary text-accent-primary bg-accent-primary/10'
                  : 'border-border text-text-secondary hover:text-text-primary'
              }`}
            >
              <Filter className="h-4 w-4" />
              Filters
              {hasActiveFilters && (
                <span className="bg-accent-primary text-on-accent text-xs rounded-full w-4 h-4 flex items-center justify-center">
                  !
                </span>
              )}
            </button>

            {(query || hasActiveFilters) && (
              <span className="text-sm text-text-muted">
                {total} {total === 1 ? 'result' : 'results'}
                {query && ` for "${query}"`}
              </span>
            )}
          </div>

          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
            className="px-3 py-1.5 bg-bg-secondary border border-border rounded-md text-sm text-text-primary focus:outline-none focus:border-accent-primary"
          >
            <option value="relevance">Most Relevant</option>
            <option value="date_desc">Newest First</option>
            <option value="date_asc">Oldest First</option>
          </select>
        </div>
      </div>

      {/* Filter panel */}
      {showFilters && (
        <div className="mb-6 p-4 bg-bg-secondary border border-border rounded-lg">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-medium text-text-primary">Filters</h3>
            {hasActiveFilters && (
              <button
                onClick={clearFilters}
                className="flex items-center gap-1 text-xs text-text-muted hover:text-text-primary transition-colors"
              >
                <X className="h-3 w-3" />
                Clear all
              </button>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {/* Game filter */}
            <div>
              <label className="block text-xs text-text-muted mb-1">Game</label>
              <select
                value={selectedGameId || ''}
                onChange={(e) => setSelectedGameId(e.target.value ? Number(e.target.value) : null)}
                className="w-full px-2 py-1.5 bg-bg-primary border border-border rounded text-sm text-text-primary focus:outline-none focus:border-accent-primary"
              >
                <option value="">All games</option>
                {games.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.name}
                  </option>
                ))}
              </select>
            </div>

            {/* Date from */}
            <div>
              <label className="block text-xs text-text-muted mb-1">From</label>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                className="w-full px-2 py-1.5 bg-bg-primary border border-border rounded text-sm text-text-primary focus:outline-none focus:border-accent-primary"
              />
            </div>

            {/* Date to */}
            <div>
              <label className="block text-xs text-text-muted mb-1">To</label>
              <input
                type="date"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
                className="w-full px-2 py-1.5 bg-bg-primary border border-border rounded text-sm text-text-primary focus:outline-none focus:border-accent-primary"
              />
            </div>

            {/* Favorites only */}
            <div className="flex items-end">
              <label className="flex items-center gap-2 cursor-pointer py-1.5">
                <input
                  type="checkbox"
                  checked={favoritesOnly}
                  onChange={(e) => setFavoritesOnly(e.target.checked)}
                  className="rounded border-border text-accent-primary focus:ring-accent-primary"
                />
                <span className="text-sm text-text-secondary">
                  <Heart className="h-3 w-3 inline mr-1 text-red-400" />
                  Favorites only
                </span>
              </label>
            </div>
          </div>
        </div>
      )}

      {/* Results */}
      {!query && !hasActiveFilters && !loading && (
        <EmptyState
          icon={<Search className="h-12 w-12" />}
          title="Search your screenshots"
          description="Search across annotations, game names, filenames, and Steam descriptions."
        />
      )}

      {loading && results.length === 0 && (
        <div className="flex items-center justify-center py-12">
          <LoadingSpinner size="lg" />
        </div>
      )}

      {(query || hasActiveFilters) && !loading && results.length === 0 && (
        <EmptyState
          icon={<Search className="h-12 w-12" />}
          title="No results found"
          description={query
            ? `No screenshots matching "${query}". Try a different search term or adjust your filters.`
            : 'No screenshots match these filters.'}
        />
      )}

      {results.length > 0 && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {results.map((result) => (
              <SearchResultCard key={result.screenshot_id} result={result} onOpen={openCapture} />
            ))}
          </div>

          {hasMore && (
            <div className="flex justify-center mt-6">
              <button
                onClick={() => performSearch(page + 1)}
                disabled={loading}
                className="flex items-center gap-2 px-6 py-2 bg-bg-secondary border border-border rounded-md text-sm text-text-primary hover:bg-bg-tertiary transition-colors disabled:opacity-50"
              >
                {loading && <Loader2 className="h-4 w-4 animate-spin" />}
                Load More
              </button>
            </div>
          )}
        </>
      )}

      {captureId !== null && (
        <ScreenshotViewer
          captureId={captureId}
          order={resultIds}
          total={total}
          onNearEnd={loadMoreResults}
          items={viewerItems}
          game={viewedResult && { id: viewedResult.game_id, name: viewedResult.game_name }}
          onClose={closeViewer}
          onNavigate={showCapture}
          onFavoriteToggle={(id, isFavorite) => updateResult(id, { is_favorite: isFavorite })}
          onAnnotationChanged={(id, hasAnnotation) => updateResult(id, { has_annotation: hasAnnotation })}
          onGroupingChanged={() => { closeViewer(); void performSearch(1); }}
          onDeleted={handleViewerDeleted}
        />
      )}
    </div>
  );
}

function SearchResultCard({ result, onOpen }: { result: SearchResult; onOpen: (id: number) => void }) {
  // Thumbnails need the auth token and media version like every other grid;
  // without the token they all returned 401 when login is enabled.
  const thumbnailUrl = result.screenshot_id
    ? getThumbnailUrl(result.screenshot_id, 'sm', result.media_version)
    : null;
  const thumbnailSrcSet = result.screenshot_id
    ? `${thumbnailUrl} 300w, ${getThumbnailUrl(result.screenshot_id, 'md', result.media_version)} 800w`
    : undefined;

  return (
    <Link
      // A new tab gets the capture on its game's page; a plain click opens it right here.
      to={`/games/${result.game_id}?capture=${result.screenshot_id}`}
      onClick={(event: MouseEvent) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        onOpen(result.screenshot_id);
      }}
      className="group block rounded-lg overflow-hidden bg-bg-secondary border border-border hover:border-accent-primary/50 transition-all duration-200 no-underline"
    >
      {/* Thumbnail */}
      <div className="relative aspect-video bg-bg-tertiary overflow-hidden">
        {thumbnailUrl ? (
          <img
            src={thumbnailUrl}
            srcSet={thumbnailSrcSet}
            sizes="(min-width: 1280px) 25vw, (min-width: 1024px) 33vw, (min-width: 640px) 50vw, 100vw"
            alt={result.filename}
            className="w-full h-full object-cover group-hover:brightness-110 transition-all duration-200"
            loading="lazy"
            decoding="async"
          />
        ) : (
          <div className="w-full h-full flex items-center justify-center">
            <Image className="h-8 w-8 text-text-muted" />
          </div>
        )}

        {/* Badges */}
        <div className="absolute top-2 right-2 flex items-center gap-1">
          {Boolean(result.is_favorite) && (
            <div className="bg-black/75 rounded-full p-1">
              <Heart className="h-3 w-3 text-red-400 fill-red-400" />
            </div>
          )}
          {Boolean(result.has_annotation) && (
            <div className="bg-black/75 rounded-full p-1">
              <MessageSquare className="h-3 w-3 text-accent-primary" />
            </div>
          )}
        </div>
      </div>

      {/* Info */}
      <div className="p-3">
        <p className="text-xs text-accent-primary font-medium mb-0.5">{result.game_name}</p>
        <p className="text-xs text-text-muted">
          {formatDate(result.taken_at || result.uploaded_at)}
        </p>
        {result.annotation_preview && (
          <p className="text-xs text-text-secondary mt-1 line-clamp-2">
            {result.annotation_preview}
          </p>
        )}
      </div>
    </Link>
  );
}
