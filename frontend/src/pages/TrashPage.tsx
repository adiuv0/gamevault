import { useCallback, useEffect, useState } from 'react';
import { Check, ChevronDown, Loader2, RotateCcw, Trash2 } from 'lucide-react';
import {
  deleteFromTrash,
  emptyTrash,
  getTrashThumbUrl,
  listTrash,
  listTrashCaptures,
  restoreFromTrash,
  type TrashCapture,
  type TrashItem,
} from '@/api/trash';
import { ConfirmDialog } from '@/components/shared/ConfirmDialog';
import { EmptyState } from '@/components/shared/EmptyState';
import { LoadingSpinner } from '@/components/shared/LoadingSpinner';
import { formatFileSize, timeAgo } from '@/lib/formatters';
import { countOf, daysLeft, TRASH_DAYS } from '@/lib/trash';
import { useAfterRestore, useNoticeStore } from '@/stores/noticeStore';

const PAGE = 60;

function describe(item: TrashItem): string {
  if (item.kind === 'game') {
    return item.capture_count ? `Whole game, ${countOf(item.capture_count, 'capture')}` : 'Whole game, no captures';
  }
  if (item.kind === 'file') return 'One file of a capture';
  return countOf(item.capture_count, 'capture');
}

function finalTitle(item: TrashItem): string {
  if (item.kind === 'game') return `Delete ${item.game_name} for good?`;
  return `Delete ${countOf(item.file_count, 'file')} of ${item.game_name} for good?`;
}

export function TrashPage() {
  const [items, setItems] = useState<TrashItem[] | null>(null);
  const [keepDays, setKeepDays] = useState(TRASH_DAYS);
  const [error, setError] = useState<string | null>(null);
  // The delete about to be made final: one item, or everything.
  const [confirming, setConfirming] = useState<TrashItem | 'all' | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await listTrash();
      setItems(data.items);
      setKeepDays(data.keep_days);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load the trash');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);
  useAfterRestore(load);

  const handleDelete = async () => {
    if (!confirming) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      if (confirming === 'all') await emptyTrash();
      else await deleteFromTrash(confirming.id);
      setConfirming(null);
      await load();
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : 'Could not delete it');
    } finally {
      setDeleting(false);
    }
  };

  if (!items && !error) {
    return <div className="flex justify-center py-24"><LoadingSpinner size="lg" /></div>;
  }

  const totalFiles = (items ?? []).reduce((sum, item) => sum + item.file_count, 0);
  const totalBytes = (items ?? []).reduce((sum, item) => sum + item.size_bytes, 0);
  const files = confirming === 'all' ? totalFiles : confirming?.file_count ?? 0;

  return (
    <div className="mx-auto max-w-5xl">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="display-title text-3xl text-text-primary sm:text-4xl">Trash</h1>
          <p className="mt-2 text-sm text-text-secondary">
            Deleted games and screenshots stay here for {keepDays} days. After that, their files are removed too.
          </p>
        </div>
        {items && items.length > 0 && (
          <button
            type="button"
            onClick={() => { setDeleteError(null); setConfirming('all'); }}
            className="flex items-center gap-1.5 rounded-md border border-accent-danger/30 px-3 py-1.5 text-sm text-accent-danger transition-colors hover:border-accent-danger/60"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Empty trash ({formatFileSize(totalBytes)})
          </button>
        )}
      </div>

      {error && (
        <div role="alert" className="mb-4 flex items-center justify-between gap-3 rounded-md border border-accent-danger/30 bg-accent-danger/10 px-3 py-2 text-sm text-accent-danger">
          {error}
          <button type="button" onClick={() => void load()} className="font-medium underline">Retry</button>
        </div>
      )}

      {items && items.length === 0 && (
        <EmptyState
          icon={<Trash2 className="h-12 w-12" />}
          title="The trash is empty"
          description="When you delete a game or a screenshot, you can bring it back from here."
        />
      )}

      <ul className="space-y-3">
        {(items ?? []).map((item) => (
          <TrashRow
            key={item.id}
            item={item}
            onDelete={() => { setDeleteError(null); setConfirming(item); }}
          />
        ))}
      </ul>

      {confirming && (
        <ConfirmDialog
          title={confirming === 'all' ? 'Empty the trash?' : finalTitle(confirming)}
          busy={deleting}
          error={deleteError}
          onCancel={() => setConfirming(null)}
          actions={[{ label: 'Delete for good', onClick: () => void handleDelete(), danger: true }]}
        >
          <p>
            {countOf(files, 'file')} will be removed from the library folder. This can't be undone.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}

function TrashRow({ item, onDelete }: { item: TrashItem; onDelete: () => void }) {
  const [open, setOpen] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const announceRestored = useNoticeStore((state) => state.announceRestored);
  const left = daysLeft(item.expires_at);

  const restore = async (captures?: number[]) => {
    setRestoring(true);
    setError(null);
    try {
      const result = await restoreFromTrash(item.id, captures);
      setOpen(false);
      announceRestored([result], true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't bring it back");
    } finally {
      setRestoring(false);
    }
  };

  return (
    <li className="rounded-lg border border-border bg-bg-secondary" aria-label={`${item.game_name}: ${describe(item)}`}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 p-3 sm:p-4">
        <div className="min-w-0 flex-1 basis-52">
          <h2 className="truncate text-base font-semibold text-text-primary">{item.game_name}</h2>
          <p className="text-sm text-text-secondary">{describe(item)}</p>
          <p className="mt-1 text-xs text-text-secondary">
            Deleted {timeAgo(item.deleted_at)}, {formatFileSize(item.size_bytes)},{' '}
            <span className={left <= 3 ? 'text-accent-warning' : undefined}>
              {left === 0 ? 'goes today' : `${countOf(left, 'day')} left`}
            </span>
          </p>
        </div>

        {item.previews.length > 0 && (
          <div className="hidden gap-1 sm:flex" aria-hidden="true">
            {item.previews.slice(0, 4).map((id) => <Thumb key={id} fileId={id} className="h-14 w-24" />)}
          </div>
        )}

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void restore()}
            disabled={restoring}
            className="flex items-center gap-1.5 rounded-md bg-accent-primary px-3 py-1.5 text-sm font-semibold text-on-accent transition-colors hover:bg-accent-primary/90 disabled:opacity-60"
          >
            {restoring ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5" />}
            Restore
          </button>
          {item.capture_count > 1 && (
            <button
              type="button"
              onClick={() => setOpen((value) => !value)}
              aria-expanded={open}
              className="flex items-center gap-1 rounded-md border border-border px-3 py-1.5 text-sm text-text-secondary transition-colors hover:text-text-primary"
            >
              Choose
              <ChevronDown className={`h-3.5 w-3.5 transition-transform ${open ? 'rotate-180' : ''}`} />
            </button>
          )}
          <button
            type="button"
            onClick={onDelete}
            disabled={restoring}
            className="rounded-md p-2 text-text-muted transition-colors hover:bg-accent-danger/10 hover:text-accent-danger disabled:opacity-50"
            title="Delete for good"
            aria-label="Delete for good"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        </div>
      </div>

      {error && <p role="alert" className="border-t border-border px-4 py-2 text-sm text-accent-danger">{error}</p>}
      {open && <CapturePicker item={item} busy={restoring} onRestore={(captures) => void restore(captures)} />}
    </li>
  );
}

function CapturePicker({ item, busy, onRestore }: {
  item: TrashItem;
  busy: boolean;
  onRestore: (captures: number[]) => void;
}) {
  const [captures, setCaptures] = useState<TrashCapture[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());

  const loadPage = useCallback(async (offset: number) => {
    setLoading(true);
    setError(null);
    try {
      const page = await listTrashCaptures(item.id, offset, PAGE);
      setCaptures((current) => (offset === 0 ? page.captures : [...current, ...page.captures]));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load the captures');
    } finally {
      setLoading(false);
    }
  }, [item.id]);

  useEffect(() => {
    void loadPage(0);
  }, [loadPage]);

  const toggle = (key: number) => {
    setSelected((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  };

  return (
    <div className="border-t border-border p-3 sm:p-4">
      <div className="grid grid-cols-[repeat(auto-fill,minmax(8.5rem,1fr))] gap-2">
        {captures.map((capture) => {
          const active = selected.has(capture.capture_key);
          return (
            <button
              key={capture.capture_key}
              type="button"
              onClick={() => toggle(capture.capture_key)}
              aria-pressed={active}
              aria-label={capture.filename}
              title={capture.filename}
              className={`relative overflow-hidden rounded-md outline-offset-2 transition ${
                active ? 'ring-2 ring-accent-primary' : 'opacity-80 hover:opacity-100'
              }`}
            >
              <Thumb fileId={capture.file_id} className="aspect-video w-full" />
              {active && (
                <span className="absolute right-1.5 top-1.5 rounded-full bg-accent-primary p-0.5 text-on-accent">
                  <Check className="h-3.5 w-3.5" />
                </span>
              )}
            </button>
          );
        })}
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-accent-danger">{error}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={() => onRestore([...selected])}
          disabled={selected.size === 0 || busy}
          className="rounded-md bg-accent-primary px-3 py-1.5 text-sm font-semibold text-on-accent transition-colors hover:bg-accent-primary/90 disabled:opacity-50"
        >
          {selected.size === 0 ? 'Pick captures to restore' : `Restore ${countOf(selected.size, 'capture')}`}
        </button>
        {loading && <Loader2 className="h-4 w-4 animate-spin text-text-muted" />}
        {!loading && captures.length < item.capture_count && (
          <button
            type="button"
            onClick={() => void loadPage(captures.length)}
            className="text-sm text-text-secondary underline hover:text-text-primary"
          >
            Load more
          </button>
        )}
      </div>
    </div>
  );
}

function Thumb({ fileId, className }: { fileId: number; className: string }) {
  const [broken, setBroken] = useState(false);
  if (broken) return <span className={`block rounded bg-bg-tertiary ${className}`} />;
  return (
    <img
      src={getTrashThumbUrl(fileId)}
      alt=""
      loading="lazy"
      decoding="async"
      onError={() => setBroken(true)}
      className={`block rounded object-cover ${className}`}
    />
  );
}
