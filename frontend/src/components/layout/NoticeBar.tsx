import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertCircle, CheckCircle2, Loader2, Trash2, Undo2, X } from 'lucide-react';
import { useNoticeStore, type Notice } from '@/stores/noticeStore';

const SHOW_MS = 10_000;

/** A short message at the bottom, with Undo after a delete. Sits above the viewer. */
export function NoticeBar() {
  const notice = useNoticeStore((state) => state.notice);
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-4 z-[55] flex justify-center px-4">
      {notice && <NoticeMessage key={notice.id} notice={notice} />}
    </div>
  );
}

function NoticeMessage({ notice }: { notice: Notice }) {
  const undoing = useNoticeStore((state) => state.undoing);
  const undo = useNoticeStore((state) => state.undo);
  const dismiss = useNoticeStore((state) => state.dismiss);
  // It waits while the pointer or the keyboard is on it.
  const [held, setHeld] = useState(false);

  useEffect(() => {
    if (held || undoing) return;
    const timer = setTimeout(dismiss, SHOW_MS);
    return () => clearTimeout(timer);
  }, [dismiss, held, undoing]);

  const Icon = notice.failed ? AlertCircle : notice.trashIds ? Trash2 : CheckCircle2;
  return (
    <div
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={() => setHeld(false)}
      className="pointer-events-auto flex max-w-full items-center gap-3 rounded-lg border border-border bg-bg-secondary py-2 pl-4 pr-2 text-sm text-text-primary shadow-xl shadow-black/60"
    >
      <Icon className={`h-4 w-4 flex-shrink-0 ${notice.failed ? 'text-accent-danger' : 'text-text-secondary'}`} />
      <span className="min-w-0 break-words">{notice.text}</span>
      {notice.link && (
        <Link
          to={notice.link.to}
          onClick={dismiss}
          className="flex-shrink-0 whitespace-nowrap font-semibold text-accent-primary no-underline hover:underline"
        >
          {notice.link.label}
        </Link>
      )}
      {notice.trashIds && (
        <button
          type="button"
          onClick={() => void undo()}
          disabled={undoing}
          className="flex flex-shrink-0 items-center gap-1.5 rounded-md bg-bg-tertiary px-3 py-1.5 font-semibold text-accent-primary transition-colors hover:bg-bg-tertiary/70 disabled:opacity-60"
        >
          {undoing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Undo2 className="h-3.5 w-3.5" />}
          Undo
        </button>
      )}
      <button
        type="button"
        onClick={dismiss}
        className="flex-shrink-0 rounded-md p-1.5 text-text-muted transition-colors hover:text-text-primary"
        aria-label="Dismiss message"
      >
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}
