export interface Game {
  id: number;
  name: string;
  folder_name: string;
  steam_app_id: number | null;
  cover_image_path: string | null;
  /** Public gallery only: set when the game has a cover. */
  cover_version?: string | null;
  /** "#rrggbb" taken from the cover art; null or empty when the cover has no usable colour. */
  accent_color?: string | null;
  developer: string | null;
  publisher: string | null;
  release_date: string | null;
  genres: string | null;
  description: string | null;
  is_public: boolean;
  screenshot_count: number;
  first_screenshot_date: string | null;
  last_screenshot_date: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScreenshotVariant {
  id: number;
  filename: string;
  media_version: string;
  file_size: number | null;
  width: number | null;
  height: number | null;
  format: string | null;
  taken_at: string | null;
  uploaded_at: string;
  source?: 'upload' | 'steam_import' | 'steam_local' | 'specialk_import';
  is_favorite?: boolean;
  has_annotation?: boolean;
}

export interface ScreenshotListItem {
  id: number;
  game_id: number;
  filename: string;
  media_version: string;
  taken_at: string | null;
  uploaded_at: string;
  is_favorite?: boolean;
  has_annotation?: boolean;
  variant_count: number;
}

export interface ScreenshotPage {
  screenshots: ScreenshotListItem[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
  next_cursor: string | null;
}

export interface CaptureOrder {
  game_id: number;
  game_name: string;
  capture_id: number;
  /** Every capture of the game, in viewing order. */
  ids: number[];
}

export interface PublicScreenshot extends ScreenshotVariant {
  game_id: number;
  variant_count: number;
  variants: ScreenshotVariant[];
}

export interface Screenshot extends PublicScreenshot {
  file_path: string;
  thumbnail_path_sm: string | null;
  thumbnail_path_md: string | null;
  steam_screenshot_id: string | null;
  steam_description: string | null;
  source: 'upload' | 'steam_import' | 'steam_local' | 'specialk_import';
  is_favorite: boolean;
  view_count: number;
  exif_data: string | null;
  has_annotation: boolean;
  capture_group_id?: number | null;
  created_at: string;
  updated_at: string;
}

export interface Annotation {
  id: number;
  screenshot_id: number;
  content: string;
  content_html: string | null;
  created_at: string;
  updated_at: string;
}

export interface ShareLink {
  id: number;
  screenshot_id: number;
  token: string;
  url: string;
  is_active: boolean;
  expires_at: string | null;
  view_count: number;
  created_at: string;
}

export interface AuthStatus {
  authenticated: boolean;
  setup_required: boolean;
  auth_disabled: boolean;
}

export interface AuthResponse {
  token: string;
  expires_in_days: number;
}

export type ViewMode = 'grid' | 'list';
export type SortOption = 'name' | 'date' | 'count';
