import { useEffect, useState } from 'react';
import { Loader2, RefreshCw, Square } from 'lucide-react';
import { getHdrRedo, startHdrRedo, stopHdrRedo, type HdrRedoStatus } from '@/api/settings';
import { ProgressBar } from '@/components/shared/ProgressBar';
import { formatSessionLength } from '@/lib/formatters';

const files = (count: number) => `${count.toLocaleString()} HDR ${count === 1 ? 'file' : 'files'}`;

const timeLeft = (seconds: number) =>
  seconds < 60 ? 'under a minute' : `about ${formatSessionLength(Math.round(seconds / 60))}`;

/** The button that converts the HDR files already in the library again, and its progress. */
export function HdrRedo({ unsaved }: { unsaved: boolean }) {
  const [status, setStatus] = useState<HdrRedoStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const running = status?.state === 'running';

  useEffect(() => {
    getHdrRedo().then(setStatus).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      getHdrRedo().then(setStatus).catch(() => undefined);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [running]);

  const run = async (action: () => Promise<HdrRedoStatus>) => {
    try {
      setBusy(true);
      setError(null);
      setStatus(await action());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That did not work');
    } finally {
      setBusy(false);
    }
  };

  if (!status || (status.files === 0 && !running)) return null;

  const { state, processed, total, errors, seconds_left: secondsLeft } = status;
  const interrupted = state === 'stopped' || state === 'failed';
  const failures = errors > 0 ? ` ${errors.toLocaleString()} could not be read.` : '';

  return (
    <div className="border-t border-border pt-4">
      <h3 className="text-sm font-medium text-text-primary">HDR captures already in the library</h3>
      {running ? (
        <div className="mt-2 space-y-2" role="status">
          <ProgressBar value={total ? (processed / total) * 100 : 0} size="sm" />
          <p className="text-xs text-text-muted">
            {`${processed.toLocaleString()} of ${files(total)} converted`}
            {secondsLeft != null && `, ${timeLeft(secondsLeft)} left`}.
            {failures} You can leave this page; it goes on by itself.
          </p>
        </div>
      ) : (
        <p className="text-xs text-text-muted mt-1">
          {`Captures you add from now on get the saved look, and real HDR in the viewer. Convert the ${files(status.files)} you already have to match. `}
          This can take hours in a large library. The original files don&apos;t change.
        </p>
      )}

      <div className="flex flex-wrap items-center gap-3 mt-3">
        <button
          type="button"
          onClick={() => run(running ? stopHdrRedo : startHdrRedo)}
          disabled={busy || (!running && unsaved)}
          className="flex items-center gap-2 px-3 py-1.5 bg-bg-tertiary text-text-primary rounded-md text-sm hover:bg-bg-tertiary/80 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {busy ? <Loader2 className="h-4 w-4 animate-spin" />
            : running ? <Square className="h-4 w-4" />
              : <RefreshCw className="h-4 w-4" />}
          {running ? 'Stop' : interrupted ? 'Continue converting' : 'Convert again'}
        </button>
        <span className="text-xs text-text-muted" aria-live="polite">
          {error ? <span className="text-accent-danger">{error}</span>
            : !running && unsaved ? 'Save the new settings first.'
              : state === 'stopped' ? `Stopped at ${processed.toLocaleString()} of ${files(total)}.${failures}`
                : state === 'failed' ? `Interrupted at ${processed.toLocaleString()} of ${files(total)}.${failures}`
                  : state === 'done' ? `Last time: ${files(processed)} converted.${failures}`
                    : null}
        </span>
      </div>
    </div>
  );
}
