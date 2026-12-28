import { useEffect, useCallback, useMemo, useState } from 'react';
import {
  X,
  ChevronLeft,
  ChevronRight,
  Info,
  Download,
  Loader2,
  Repeat2,
} from 'lucide-react';
import {
  galleryFullUrl,
  galleryGetScreenshot,
  galleryImageUrl,
  galleryPreviewUrl,
} from '@/api/gallery';
import { formatDateTime, formatFileSize } from '@/lib/formatters';
import { ProgressiveImage } from '@/components/shared/ProgressiveImage';
import { ViewerStage } from '@/components/shared/ViewerStage';
import { useViewerCapture } from '@/hooks/useViewerCapture';
import { isPlainShortcut } from '@/lib/keyboard';
import type {
  PublicScreenshot,
  ScreenshotListItem,
  ScreenshotVariant,
} from '@/lib/types';

function getVariants(
  screenshot: PublicScreenshot | undefined,
  listItem: ScreenshotListItem | undefined,
): ScreenshotVariant[] {
  if (screenshot) return screenshot.variants.length ? screenshot.variants : [screenshot];
  if (!listItem) return [];
  return [{
    id: listItem.id,
    filename: listItem.filename,
    media_version: listItem.media_version,
    file_size: null,
    width: null,
    height: null,
    format: null,
    taken_at: listItem.taken_at,
    uploaded_at: listItem.uploaded_at,
  }];
}

function variantLabel(variant: ScreenshotVariant, index: number, variants: ScreenshotVariant[]): string {
  const format = variant.format?.toUpperCase() || 'FILE';
  const sameFormatCount = variants.filter((item) => item.format === variant.format).length;
  return sameFormatCount > 1 ? `${format} ${index + 1}` : format;
}

interface GalleryScreenshotViewerProps {
  captureId: number;
  /** Capture ids in the order the arrows follow. */
  order: number[];
  total?: number;
  items: ScreenshotListItem[];
  onClose: () => void;
  onNavigate: (id: number) => void;
}

export function GalleryScreenshotViewer({
  captureId,
  order,
  total,
  items,
  onClose,
  onNavigate,
}: GalleryScreenshotViewerProps) {
  const [showInfo, setShowInfo] = useState(false);
  const [activeVariantId, setActiveVariantId] = useState<number | null>(null);
  const [originalFailures, setOriginalFailures] = useState<Record<number, boolean>>({});

  const { item: listItem, details: screenshot, detailError, index, count, prevId, nextId } = useViewerCapture({
    captureId, order, total, items, fetchDetails: galleryGetScreenshot, previewUrl: galleryPreviewUrl,
  });
  const variants = useMemo(
    () => getVariants(screenshot, listItem),
    [screenshot, listItem],
  );
  const activeVariant = variants.find((variant) => variant.id === activeVariantId)
    || variants[0]
    || listItem;
  // Browsers can't decode these; the server renders them to a full-size JPEG.
  const needsRender = ['jxr', 'wdp', 'tif', 'tiff'].includes(
    activeVariant?.format?.toLowerCase() || '',
  ) || /\.(jxr|wdp|tiff?)$/i.test(activeVariant?.filename || '');
  const usePreview = !!activeVariant && !!originalFailures[activeVariant.id];

  const handleCycleVariant = useCallback(() => {
    if (variants.length < 2 || !activeVariant) return;
    const currentVariantIndex = variants.findIndex((variant) => variant.id === activeVariant.id);
    setActiveVariantId(variants[(currentVariantIndex + 1) % variants.length].id);
  }, [activeVariant, variants]);

  const handlePrev = useCallback(() => {
    if (prevId !== null) onNavigate(prevId);
  }, [prevId, onNavigate]);

  const handleNext = useCallback(() => {
    if (nextId !== null) onNavigate(nextId);
  }, [nextId, onNavigate]);

  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      if (!isPlainShortcut(e)) return;
      switch (e.key.length === 1 ? e.key.toLowerCase() : e.key) {
        case 'Escape':
          onClose();
          break;
        case 'ArrowLeft':
          handlePrev();
          break;
        case 'ArrowRight':
          handleNext();
          break;
        case 'i':
          setShowInfo((prev) => !prev);
          break;
        case 'h':
          handleCycleVariant();
          break;
      }
    },
    [onClose, handlePrev, handleNext, handleCycleVariant],
  );

  useEffect(() => {
    document.addEventListener('keydown', handleKeyDown);
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = '';
    };
  }, [handleKeyDown]);

  if (!listItem || !activeVariant) {
    return (
      <div className="fixed inset-0 z-50 bg-black/95 flex flex-col items-center justify-center gap-4 text-sm text-text-secondary">
        {detailError ? (
          <>
            <p role="alert">This capture can't be shown. It may have been removed.</p>
            <button
              onClick={onClose}
              className="px-4 py-2 bg-bg-tertiary text-text-primary rounded-md hover:bg-bg-tertiary/80 transition-colors"
            >
              Close
            </button>
          </>
        ) : (
          <Loader2 className="h-6 w-6 animate-spin text-white/40" aria-label="Loading capture" />
        )}
      </div>
    );
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/95 flex flex-col">
      {/* Top bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 sm:px-4 py-3 bg-black/50">
        <div className="min-w-0 flex items-center gap-3 sm:gap-4">
          {index >= 0 && (
            <span className="text-sm text-text-secondary whitespace-nowrap tabular-nums">
              {(index + 1).toLocaleString()} / {count.toLocaleString()}
            </span>
          )}
          <span className="text-sm text-text-muted truncate max-w-[10rem] sm:max-w-xs">
            {activeVariant.filename}
          </span>
          {!screenshot && !detailError && (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-white/40" />
          )}
        </div>

        <div className="flex flex-wrap items-center justify-end gap-1 sm:gap-2">
          {variants.length > 1 && (
            <div className="flex items-center rounded-md bg-white/5 p-0.5" title="Switch file variant (h)">
              <Repeat2 className="h-4 w-4 text-white/50 mx-1.5" />
              {variants.map((variant, index) => (
                <button
                  key={variant.id}
                  type="button"
                  onClick={() => setActiveVariantId(variant.id)}
                  className={`px-2 py-1 rounded text-xs transition-colors ${
                    activeVariant.id === variant.id
                      ? 'bg-white/15 text-white'
                      : 'text-white/60 hover:text-white'
                  }`}
                >
                  {variantLabel(variant, index, variants)}
                </button>
              ))}
            </div>
          )}

          <button
            onClick={() => setShowInfo(!showInfo)}
            className={`p-2 rounded-md hover:bg-white/10 transition-colors ${
              showInfo ? 'bg-white/10' : ''
            }`}
            title="Toggle info (i)"
          >
            <Info className="h-5 w-5 text-white/70" />
          </button>

          <a
            href={galleryImageUrl(activeVariant.id, activeVariant.media_version)}
            download={activeVariant.filename}
            className="p-2 rounded-md hover:bg-white/10 transition-colors"
            title="Download"
          >
            <Download className="h-5 w-5 text-white/70" />
          </a>

          <button
            onClick={onClose}
            className="p-2 rounded-md hover:bg-white/10 transition-colors"
            title="Close (Esc)"
          >
            <X className="h-5 w-5 text-white/70" />
          </button>
        </div>
      </div>

      {/* Main area */}
      <div className="flex-1 flex relative overflow-hidden">
        {/* Navigation arrows */}
        {prevId !== null && (
          <button
            onClick={handlePrev}
            aria-label="Previous capture"
            className="absolute left-2 top-1/2 -translate-y-1/2 z-10 p-3 rounded-full bg-black/50 hover:bg-black/70 transition-colors"
          >
            <ChevronLeft className="h-6 w-6 text-white" />
          </button>
        )}
        {nextId !== null && (
          <button
            onClick={handleNext}
            aria-label="Next capture"
            className="absolute right-2 top-1/2 -translate-y-1/2 z-10 p-3 rounded-full bg-black/50 hover:bg-black/70 transition-colors"
          >
            <ChevronRight className="h-6 w-6 text-white" />
          </button>
        )}

        {/* Image */}
        <ViewerStage
          captureId={listItem.id}
          imageWidth={activeVariant.width}
          onPrev={prevId !== null ? handlePrev : undefined}
          onNext={nextId !== null ? handleNext : undefined}
          onClose={onClose}
          className={showInfo ? 'sm:mr-80' : ''}
        >
          <ProgressiveImage
            key={activeVariant.id}
            previewUrl={galleryPreviewUrl(activeVariant.id, activeVariant.media_version)}
            originalUrl={usePreview
              ? null
              : (needsRender ? galleryFullUrl : galleryImageUrl)(activeVariant.id, activeVariant.media_version)}
            alt={activeVariant.filename}
            className="max-w-full max-h-full object-contain select-none"
            onOriginalError={() => {
              setOriginalFailures((current) => ({
                ...current,
                [activeVariant.id]: true,
              }));
            }}
          />
        </ViewerStage>

        {/* Info panel */}
        {showInfo && (
          <div className="absolute right-0 top-0 bottom-0 w-full sm:w-80 bg-bg-secondary/95 backdrop-blur border-l border-border overflow-y-auto">
            <div className="p-4 space-y-4">
              <h3 className="text-sm font-medium text-text-primary">Details</h3>

              {!screenshot ? (
                <p className="text-sm text-text-muted">
                  {detailError ? 'Details are temporarily unavailable.' : 'Loading details...'}
                </p>
              ) : (
                <div className="space-y-3 text-sm">
                  <InfoRow label="Filename" value={activeVariant.filename} />
                  <InfoRow
                    label="Date"
                    value={formatDateTime(activeVariant.taken_at || activeVariant.uploaded_at)}
                  />
                  {activeVariant.width && activeVariant.height && (
                    <InfoRow
                      label="Dimensions"
                      value={`${activeVariant.width} x ${activeVariant.height}`}
                    />
                  )}
                  <InfoRow
                    label="Size"
                    value={formatFileSize(activeVariant.file_size)}
                  />
                  {activeVariant.format && (
                    <InfoRow label="Format" value={activeVariant.format.toUpperCase()} />
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function InfoRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-text-muted text-xs mb-0.5">{label}</p>
      <p className="text-text-secondary break-all">{value}</p>
    </div>
  );
}
