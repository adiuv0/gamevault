import {
  useCallback, useEffect, useLayoutEffect, useRef, useState,
  type PointerEvent as ReactPointerEvent, type ReactNode,
} from 'react';
import { isPlainShortcut } from '@/lib/keyboard';

const MAX_ZOOM = 8;
const FIT = { scale: 1, x: 0, y: 0 };
type View = typeof FIT;
type Point = { x: number; y: number };

interface ViewerStageProps {
  /** Zoom resets when this changes. Switching files of one capture keeps it, to compare them. */
  captureId: number;
  /** The file's real width in pixels, for "actual size". */
  imageWidth?: number | null;
  onPrev?: () => void;
  onNext?: () => void;
  onClose: () => void;
  className?: string;
  children: ReactNode;
}

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

/**
 * Holds the viewer's image. Mouse: click or wheel zooms, dragging moves. Touch:
 * pinch or double-tap zooms, swiping sideways steps, swiping down closes.
 * Keys: z toggles zoom, + and - change it, 0 fits the image again.
 */
export function ViewerStage({
  captureId, imageWidth, onPrev, onNext, onClose, className = '', children,
}: ViewerStageProps) {
  const stageRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const view = useRef<View>(FIT);
  const [zoomed, setZoomed] = useState(false);
  const latest = useRef({ imageWidth, onPrev, onNext, onClose });
  useLayoutEffect(() => {
    latest.current = { imageWidth, onPrev, onNext, onClose };
  });

  const pointers = useRef(new Map<number, Point>());
  const gesture = useRef({
    start: { x: 0, y: 0 }, time: 0, from: FIT as View, moved: false, axis: null as 'x' | 'y' | null,
  });
  const lastTap = useRef({ x: 0, y: 0, time: 0 });

  // Written straight to the element: a drag shouldn't re-render the viewer on every move.
  const setTransform = useCallback((transform: string, animate = false) => {
    const content = contentRef.current;
    if (!content) return;
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    content.style.transition = animate && !still ? 'transform 160ms ease-out' : 'none';
    content.style.transform = transform;
  }, []);

  const apply = useCallback((next: View, animate = false) => {
    const stage = stageRef.current;
    const image = contentRef.current?.querySelector('img');
    if (!stage || !image || next.scale <= 1.01) {
      view.current = FIT;
      setTransform('', animate);
      setZoomed(false);
      return;
    }
    // Keep the image's edges from being dragged past the middle of the screen.
    const maxX = Math.max(0, (image.offsetWidth * next.scale - stage.clientWidth) / 2);
    const maxY = Math.max(0, (image.offsetHeight * next.scale - stage.clientHeight) / 2);
    view.current = { scale: next.scale, x: clamp(next.x, -maxX, maxX), y: clamp(next.y, -maxY, maxY) };
    setTransform(`translate(${view.current.x}px, ${view.current.y}px) scale(${next.scale})`, animate);
    setZoomed(true);
  }, [setTransform]);

  /** Zoom while the spot under the pointer (or the middle) stays where it is. */
  const zoomTo = useCallback((wanted: number, at?: Point, animate = false) => {
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect) return;
    const scale = clamp(wanted, 1, MAX_ZOOM);
    const x = at ? at.x - rect.left - rect.width / 2 : 0;
    const y = at ? at.y - rect.top - rect.height / 2 : 0;
    const { current } = view;
    const ratio = scale / current.scale;
    apply({ scale, x: x - (x - current.x) * ratio, y: y - (y - current.y) * ratio }, animate);
  }, [apply]);

  const toggleZoom = useCallback((at?: Point) => {
    if (view.current.scale > 1) {
      apply(FIT, true);
      return;
    }
    const image = contentRef.current?.querySelector('img');
    if (!image?.offsetWidth) return;
    const pixels = latest.current.imageWidth || image.naturalWidth;
    const actualSize = pixels / (image.offsetWidth * window.devicePixelRatio);
    zoomTo(Math.max(2, actualSize), at, true);
  }, [apply, zoomTo]);

  useLayoutEffect(() => {
    apply(FIT);
  }, [apply, captureId]);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const pixels = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? event.deltaY * 16 : event.deltaY;
      // Trackpad pinches arrive as small Ctrl+wheel steps.
      zoomTo(view.current.scale * Math.exp(-pixels * (event.ctrlKey ? 0.01 : 0.002)), { x: event.clientX, y: event.clientY });
    };
    const onKey = (event: KeyboardEvent) => {
      if (!isPlainShortcut(event)) return;
      if (event.key.toLowerCase() === 'z') toggleZoom();
      else if (event.key === '+' || event.key === '=') zoomTo(view.current.scale * 1.4, undefined, true);
      else if (event.key === '-') zoomTo(view.current.scale / 1.4, undefined, true);
      else if (event.key === '0') apply(FIT, true);
    };
    const onResize = () => apply(view.current);
    // React's wheel listener is passive, which would let the page scroll too.
    stage.addEventListener('wheel', onWheel, { passive: false });
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', onResize);
    return () => {
      stage.removeEventListener('wheel', onWheel);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', onResize);
    };
  }, [apply, toggleZoom, zoomTo]);

  const begin = (point: Point, moved: boolean) => {
    gesture.current = { start: point, time: performance.now(), from: view.current, moved, axis: null };
  };

  const onPointerDown = (event: ReactPointerEvent) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const point = { x: event.clientX, y: event.clientY };
    pointers.current.set(event.pointerId, point);
    if (pointers.current.size === 2 && view.current.scale === 1) setTransform('');
    begin(point, pointers.current.size > 1);
  };

  const onPointerMove = (event: ReactPointerEvent) => {
    const before = pointers.current.get(event.pointerId);
    if (!before) return;
    const point = { x: event.clientX, y: event.clientY };
    const other = [...pointers.current].find(([id]) => id !== event.pointerId)?.[1];
    pointers.current.set(event.pointerId, point);

    if (other) {
      const spread = (a: Point) => Math.hypot(a.x - other.x, a.y - other.y) || 1;
      zoomTo(view.current.scale * (spread(point) / spread(before)), {
        x: (point.x + other.x) / 2, y: (point.y + other.y) / 2,
      });
      return;
    }

    const now = gesture.current;
    const dx = point.x - now.start.x;
    const dy = point.y - now.start.y;
    if (!now.moved && Math.hypot(dx, dy) < 8) return;
    now.moved = true;
    if (view.current.scale > 1) {
      apply({ scale: view.current.scale, x: now.from.x + dx, y: now.from.y + dy });
    } else if (event.pointerType !== 'mouse') {
      now.axis ??= Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
      // With nothing on that side the image only gives a little.
      const target = dx < 0 ? latest.current.onNext : latest.current.onPrev;
      if (now.axis === 'x') setTransform(`translateX(${target ? dx : dx / 4}px)`);
      else setTransform(`translateY(${Math.max(0, dy)}px)`);
    }
  };

  const onPointerUp = (event: ReactPointerEvent) => {
    if (!pointers.current.delete(event.pointerId)) return;
    const [left] = pointers.current.values();
    if (left) {
      begin(left, true); // One finger of a pinch lifted: the other goes on moving the image.
      return;
    }
    const { start, time, moved, axis } = gesture.current;
    const point = { x: event.clientX, y: event.clientY };
    if (!moved) {
      const box = contentRef.current?.querySelector('img')?.getBoundingClientRect();
      const onImage = !!box && point.x >= box.left && point.x <= box.right
        && point.y >= box.top && point.y <= box.bottom;
      if (event.pointerType === 'mouse') {
        if (onImage) toggleZoom(point);
        return;
      }
      const tap = lastTap.current;
      const isDouble = performance.now() - tap.time < 300 && Math.hypot(point.x - tap.x, point.y - tap.y) < 40;
      lastTap.current = { ...point, time: isDouble ? 0 : performance.now() };
      if (isDouble && onImage) toggleZoom(point);
      return;
    }
    if (view.current.scale > 1 || !axis) return;
    const distance = axis === 'x' ? point.x - start.x : point.y - start.y;
    const quick = Math.abs(distance) / Math.max(1, performance.now() - time) > 0.5;
    const far = Math.abs(distance) > (axis === 'x' ? 80 : 120) || (quick && Math.abs(distance) > 30);
    const { onNext: next, onPrev: prev, onClose: close } = latest.current;
    const action = axis === 'y' ? (distance > 0 ? close : undefined) : (distance < 0 ? next : prev);
    setTransform('', !(far && action));
    if (far) action?.();
  };

  const onPointerCancel = (event: ReactPointerEvent) => {
    pointers.current.delete(event.pointerId);
    if (view.current.scale === 1) setTransform('', true);
  };

  return (
    <div
      ref={stageRef}
      className={`relative min-w-0 flex-1 touch-none overflow-hidden ${className}`}
      data-zoomed={zoomed}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
    >
      <div
        ref={contentRef}
        className={`absolute inset-0 flex items-center justify-center p-4 ${
          zoomed ? 'cursor-grab active:cursor-grabbing' : '[&_img]:cursor-zoom-in'
        }`}
      >
        {children}
      </div>
    </div>
  );
}
