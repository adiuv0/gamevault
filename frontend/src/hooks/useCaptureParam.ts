import { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

const PARAM = 'capture';

function withCapture(search: string, id: number | null): string {
  const params = new URLSearchParams(search);
  if (id === null) params.delete(PARAM);
  else params.set(PARAM, String(id));
  return params.size ? `?${params}` : '';
}

/**
 * The open capture lives in the address (`?capture=123`), so it can be linked and
 * reloaded, and Back closes the viewer instead of leaving the page. Stepping to
 * another capture replaces the entry: one Back is always enough.
 */
export function useCaptureParam() {
  const location = useLocation();
  const navigate = useNavigate();
  const value = new URLSearchParams(location.search).get(PARAM);
  const inAddress = value && /^\d+$/.test(value) ? Number(value) : null;
  // The router applies address changes a little later. Without showing the capture
  // at once, the second of two quick arrow presses would step from the old one.
  const [ahead, setAhead] = useState<{ from: string; id: number } | null>(null);
  const captureId = inAddress !== null && ahead?.from === location.key ? ahead.id : inAddress;

  const current = useRef(location);
  const closing = useRef(false);
  useLayoutEffect(() => {
    current.current = location;
    closing.current = false;
  }, [location]);

  const open = useCallback((id: number) => {
    navigate({ search: withCapture(current.current.search, id) }, { state: { openedViewer: true } });
  }, [navigate]);

  const show = useCallback((id: number) => {
    setAhead({ from: current.current.key, id });
    navigate(
      { search: withCapture(current.current.search, id) },
      { replace: true, state: current.current.state },
    );
  }, [navigate]);

  const close = useCallback(() => {
    // A second Escape before the address changes must not go back twice.
    if (closing.current) return;
    closing.current = true;
    if (current.current.state?.openedViewer) navigate(-1);
    else navigate({ search: withCapture(current.current.search, null) }, { replace: true });
  }, [navigate]);

  return { captureId, open, show, close };
}
