import type { Ref } from 'react';
import type { VirtuosoGridHandle } from 'react-virtuoso';
import { ScreenshotCard } from './ScreenshotCard';
import { VirtualizedScreenshotGrid } from './VirtualizedScreenshotGrid';
import type { ScreenshotListItem } from '@/lib/types';

interface ScreenshotGalleryProps {
  screenshots: ScreenshotListItem[];
  onSelect: (index: number, shiftKey?: boolean) => void;
  onEndReached?: () => void;
  selecting?: boolean;
  selectedIds?: ReadonlySet<number>;
  gridRef?: Ref<VirtuosoGridHandle>;
}

export function ScreenshotGallery({
  screenshots,
  onSelect,
  onEndReached,
  selecting = false,
  selectedIds,
  gridRef,
}: ScreenshotGalleryProps) {
  return (
    <VirtualizedScreenshotGrid
      screenshots={screenshots}
      onSelect={onSelect}
      onEndReached={onEndReached}
      gridRef={gridRef}
      renderItem={(screenshot, index, select) => (
        <ScreenshotCard
          screenshot={screenshot}
          index={index}
          onSelect={select}
          selecting={selecting}
          selected={selecting && !!selectedIds?.has(screenshot.id)}
        />
      )}
    />
  );
}
