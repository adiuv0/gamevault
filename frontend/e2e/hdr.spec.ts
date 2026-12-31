import { test, expect, type Page } from '@playwright/test';

/** A server with 6,500 HDR files whose redo goes 500 files further on every look. */
async function server(page: Page, start: object = {}) {
  const settings = {
    base_url: 'http://localhost', library_dir: '/data/library', thumbnail_dir: '/data/thumbnails',
    auth_disabled: true, import_rate_limit_ms: 500, thumbnail_quality: 85, preview_max_width: 1920,
    max_upload_size_mb: 512, max_upload_batch_size_mb: 2048, max_upload_files: 200, token_expiry_days: 30,
    has_steam_api_key: false, has_steamgriddb_api_key: false, has_igdb_credentials: false,
    library_size: '1 GB', library_size_bytes: 1, thumbnail_cache_size: '1 GB', thumbnail_cache_size_bytes: 1,
    game_count: 1, screenshot_count: 6500, annotation_count: 0, active_share_count: 0, import_session_count: 0,
    specialk_path: '', tone_map_algorithm: 'natural', tone_map_exposure: 1,
  };
  const redo = {
    files: 6500, state: 'idle', processed: 0, total: 0, errors: 0,
    seconds_left: null as number | null, finished_at: null, ...start,
  };
  const calls: string[] = [];
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    if (!path.startsWith('/api/')) return route.continue();
    if (method !== 'GET') calls.push(`${method} ${path.replace('/api', '')} ${request.postData() ?? ''}`.trim());
    let body: unknown = {};
    if (path.endsWith('/auth/verify')) body = { authenticated: true, auth_disabled: true, setup_required: false };
    else if (path === '/api/games') body = { games: [], total: 0 };
    else if (path === '/api/settings') body = settings;
    else if (path === '/api/settings/preferences') Object.assign(settings, request.postDataJSON());
    else if (path === '/api/settings/preview-cache/backfill') body = null;
    else if (path === '/api/settings/performance') body = { metrics: [], total_measurements: 0, started_at: '2026-01-01T00:00:00Z' };
    else if (path === '/api/settings/hdr/redo') {
      if (method === 'POST') Object.assign(redo, { state: 'running', total: 6500 });
      else if (method === 'DELETE') Object.assign(redo, { state: 'stopped' });
      else if (redo.state === 'running') Object.assign(redo, { processed: redo.processed + 500, seconds_left: 9360 });
      body = redo;
    } else if (path.includes('devices')) body = { devices: [] };
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
  });
  return calls;
}

test('a new HDR look is saved first, then applied to the library', async ({ page }) => {
  const calls = await server(page);
  await page.goto('/settings');
  const convert = page.getByRole('button', { name: 'Convert again' });
  await expect(page.getByText('Convert the 6,500 HDR files you already have')).toBeVisible();
  await expect(page.getByLabel('HDR look')).toHaveValue('natural');

  await page.getByLabel('HDR look').selectOption('aces');
  await expect(convert).toBeDisabled();
  await expect(page.getByText('Save the new settings first.')).toBeVisible();
  const section = page.locator('section', { hasText: 'Special K & HDR' });
  await section.getByRole('button', { name: 'Save' }).click();
  await expect(section.getByText('Saved', { exact: true })).toBeVisible();
  // Saving keeps the page where it was.
  await expect(convert).toBeInViewport();

  await convert.click();
  await expect(page.getByText('0 of 6,500 HDR files converted.')).toBeVisible();
  await expect(page.getByText('500 of 6,500 HDR files converted, about 2 h 36 min left.')).toBeVisible();

  await page.getByRole('button', { name: 'Stop' }).click();
  await expect(page.getByText(/^Stopped at [\d,]+ of 6,500 HDR files\.$/)).toBeVisible();
  await page.getByRole('button', { name: 'Continue converting' }).click();
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible();
  expect(calls).toEqual([
    'PUT /settings/preferences {"specialk_path":"","tone_map_algorithm":"aces","tone_map_exposure":1}',
    'POST /settings/hdr/redo', 'DELETE /settings/hdr/redo', 'POST /settings/hdr/redo',
  ]);
});

test('a finished redo says what it did', async ({ page }) => {
  await server(page, { state: 'done', processed: 6500, total: 6500, errors: 2 });
  await page.goto('/settings');
  await expect(page.getByText('Last time: 6,500 HDR files converted. 2 could not be read.')).toBeVisible();
});

test('a library without HDR captures has no redo button', async ({ page }) => {
  await server(page, { files: 0 });
  await page.goto('/settings');
  await expect(page.getByLabel('HDR look')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Convert again' })).toHaveCount(0);
});
