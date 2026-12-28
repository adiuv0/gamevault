import { test, expect, type Page } from '@playwright/test';

// Invented data only: the repository is public.
const stamp = '2026-01-02T03:04:05';
const COUNT = 320;
const svg = (label: string) => `<svg xmlns="http://www.w3.org/2000/svg" width="3840" height="2160"><rect width="100%" height="100%" fill="#345"/><text x="100" y="400" font-size="300" fill="#fff">${label}</text></svg>`;

/** One game with 320 captures, 40 more games so the library scrolls, a search and a timeline. */
async function app(page: Page, start: string) {
  const items = Array.from({ length: COUNT }, (_, i) => ({
    id: i + 1, game_id: 1, game_name: 'Lantern Test', filename: `frame-${i + 1}.png`, media_version: 'v1',
    uploaded_at: stamp, taken_at: stamp, variant_count: 1, has_annotation: false, is_favorite: false,
    format: 'png', width: 3840, height: 2160,
  }));
  const games = Array.from({ length: 60 }, (_, i) => ({
    id: i + 1, name: i === 0 ? 'Lantern Test' : `Game ${i + 1}`, folder_name: `g${i + 1}`,
    screenshot_count: COUNT, is_public: true, cover_image_path: null, updated_at: stamp,
  }));
  const calls: string[] = [];

  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace('/api/gallery/', '/api/');
    if (!url.pathname.startsWith('/api/')) return route.continue();
    calls.push(`${request.method()} ${path}`);
    const id = Number(path.split('/')[3]);
    if (/\/(thumb|preview|image|full|cover)(\/|$)/.test(path)) {
      return route.fulfill({ contentType: 'image/svg+xml', body: svg(String(id)) });
    }
    let body: unknown = {};
    if (path.endsWith('/auth/verify')) body = { authenticated: true, auth_disabled: true, setup_required: false };
    else if (path === '/api/games') {
      await new Promise((resolve) => setTimeout(resolve, 150)); // Restoring has to wait for content.
      body = { games, total: games.length };
    } else if (/^\/api\/games\/\d+$/.test(path)) body = games[id - 1];
    else if (/^\/api\/games\/\d+\/screenshots$/.test(path)) {
      const from = Number(url.searchParams.get('cursor') || 0);
      body = { screenshots: items.slice(from, from + 50), total: COUNT, next_cursor: from + 50 < COUNT ? String(from + 50) : null };
    } else if (path.endsWith('/order')) {
      body = { game_id: 1, game_name: 'Lantern Test', capture_id: id, ids: items.map((item) => item.id) };
    } else if (path.endsWith('/favorite')) {
      items[id - 1].is_favorite = !items[id - 1].is_favorite;
      body = { is_favorite: items[id - 1].is_favorite };
    } else if (/^\/api\/screenshots\/\d+$/.test(path)) {
      if (!items[id - 1]) return route.fulfill({ status: 404, json: { detail: 'Screenshot not found' } });
      body = { ...items[id - 1], variants: [items[id - 1]] };
    } else if (path === '/api/search') {
      const pageNumber = Number(url.searchParams.get('page') || 1);
      const found = items.slice(100, 160);
      body = {
        results: found.slice((pageNumber - 1) * 50, pageNumber * 50).map((item) => ({ ...item, screenshot_id: item.id })),
        total: 60, page: pageNumber, limit: 50, has_more: pageNumber === 1,
      };
    } else if (path === '/api/timeline/insights') body = { years: [], total_captures: 0 };
    else if (path === '/api/timeline') {
      const shown = [items[4], items[5]];
      body = { total_days: 1, page: 1, has_more: false, days: [{
        date: '2026-01-02', screenshot_count: COUNT, games: ['Lantern Test'], session_count: 1, session_minutes: 5,
        sessions: [{ game_id: 1, game_name: 'Lantern Test', accent_color: null, started_at: stamp, ended_at: stamp,
          duration_minutes: 5, capture_count: COUNT, hdr_count: 0, screenshot_ids: [5, 6] }],
        screenshots: shown,
      }] };
    } else if (/\/(annotation|share)$/.test(path)) body = null;
    await route.fulfill({ json: body });
  });
  await page.goto(start);
  return calls;
}

const position = (page: Page, index: number, count = COUNT) => page.getByText(`${index} / ${count}`, { exact: true });
const stage = (page: Page) => page.locator('[data-zoomed]');

test('a capture has its own address and Back closes the viewer', async ({ page }) => {
  await app(page, '/');
  await page.locator('main').getByRole('link', { name: /Lantern Test/ }).first().click();
  await page.getByRole('img', { name: 'frame-3.png', exact: true }).click();
  await expect(position(page, 3)).toBeVisible();
  await expect(page).toHaveURL(/\/games\/1\?capture=3$/);

  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await expect(position(page, 5)).toBeVisible();
  await expect(page).toHaveURL(/capture=5$/);

  // One Back closes it, whatever was viewed; the game's page stays.
  await page.goBack();
  await expect(position(page, 5)).toHaveCount(0);
  await expect(page).toHaveURL(/\/games\/1$/);
  await page.goForward();
  await expect(position(page, 5)).toBeVisible();

  // Escape twice in a row closes the viewer and nothing more.
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await expect(position(page, 5)).toHaveCount(0);
  await expect(page).toHaveURL(/\/games\/1$/);
});

test('a link opens any capture and the arrows reach all of them', async ({ page }) => {
  await app(page, '/games/1?capture=318');
  await expect(position(page, 318)).toBeVisible();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await expect(position(page, 320)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Next capture' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/\/games\/1$/);
  await expect(page.getByRole('heading', { name: 'Lantern Test' })).toBeVisible();

  await page.goto('/games/1?capture=9999');
  await expect(page.getByText("This capture can't be shown.")).toBeVisible();
  await page.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(page).toHaveURL(/\/games\/1$/);
});

test('closing the viewer lands on the capture last seen', async ({ page }) => {
  await app(page, '/games/1');
  await page.getByRole('img', { name: 'frame-1.png', exact: true }).click();
  await expect(position(page, 1)).toBeVisible();
  // As fast as the keys go: no press may be lost.
  for (let i = 2; i <= 70; i++) await page.keyboard.press('ArrowRight');
  await expect(position(page, 70)).toBeVisible();
  await expect(page).toHaveURL(/capture=70$/);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('img', { name: 'frame-70.png', exact: true })).toBeInViewport();
});

test('f marks a favourite without closing or moving', async ({ page }) => {
  const calls = await app(page, '/games/1?capture=2');
  await expect(position(page, 2)).toBeVisible();
  const heart = page.getByTitle('Toggle favorite (f)');
  await page.keyboard.press('f');
  await expect(heart).toHaveAttribute('aria-pressed', 'true');
  await page.keyboard.press('f');
  await expect(heart).toHaveAttribute('aria-pressed', 'false');
  expect(calls.filter((call) => call === 'POST /api/screenshots/2/favorite')).toHaveLength(2);
  await expect(position(page, 2)).toBeVisible();
});

test('search opens a result in place and steps through the results', async ({ page }) => {
  await app(page, '/search?q=lantern');
  await page.getByRole('img', { name: 'frame-101.png', exact: true }).click();
  await expect(position(page, 1, 60)).toBeVisible();
  await expect(page).toHaveURL(/\/search\?q=lantern&capture=101$/);
  // Past the first page of 50 results.
  for (let i = 2; i <= 53; i++) {
    await page.keyboard.press('ArrowRight');
    await expect(position(page, i, 60)).toBeVisible();
  }
  await page.goBack();
  await expect(page).toHaveURL(/\/search\?q=lantern$/);
  await expect(page.getByRole('img', { name: 'frame-101.png', exact: true })).toBeAttached();
});

test('timeline opens the capture itself, keeps its place, and links to the game', async ({ page }) => {
  await app(page, '/timeline');
  await page.getByRole('img', { name: 'frame-5.png', exact: true }).click();
  await expect(position(page, 5)).toBeVisible();
  await expect(page).toHaveURL(/\/timeline\?capture=5$/);
  await page.keyboard.press('ArrowLeft');
  await expect(position(page, 4)).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/timeline$/);
  await expect(page.getByRole('heading', { name: 'Timeline' })).toBeVisible();

  await page.getByRole('img', { name: 'frame-6.png', exact: true }).click();
  await page.getByTitle('Open Lantern Test').click();
  await expect(page).toHaveURL(/\/games\/1$/);
  await page.goBack();
  await expect(position(page, 6)).toBeVisible();
});

test('Back returns to the same place in the library, and so does the Library link', async ({ page }) => {
  await app(page, '/');
  const main = page.locator('main');
  const top = () => main.evaluate((element) => Math.round(element.scrollTop));
  await expect(page.getByRole('link', { name: /Game 30\b/ }).first()).toBeAttached();
  await main.evaluate((element) => { element.scrollTop = 900; });
  await expect.poll(top).toBe(900);
  await page.waitForTimeout(100);
  await page.locator('main a[href^="/games/"]').evaluateAll((links) => {
    const visible = links.find((link) => link.getBoundingClientRect().top > 200);
    (visible as HTMLElement).click();
  });
  await expect(page).toHaveURL(/\/games\/\d+$/);
  await expect(page.getByRole('img', { name: 'frame-1.png', exact: true })).toBeAttached();
  await expect.poll(top).toBe(0);

  await page.goBack();
  await expect.poll(top).toBe(900);
  await page.goForward();
  await expect(page.getByRole('img', { name: 'frame-1.png', exact: true })).toBeAttached();
  await main.getByRole('link', { name: 'Library' }).click();
  await expect.poll(top).toBe(900);
});

test('zoom with mouse and keys, and drag to look around', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === 'mobile', 'mouse only');
  await app(page, '/games/1?capture=7');
  await expect(position(page, 7)).toBeVisible();
  const image = stage(page).getByRole('img');
  const width = () => image.evaluate((element) => element.getBoundingClientRect().width);
  await expect.poll(width).toBeGreaterThan(900);
  const fitted = await width();

  // A click zooms to actual size: 3840 real pixels wide. Another click fits it again.
  await image.click({ position: { x: 200, y: 200 } });
  await expect.poll(width).toBeCloseTo(3840, -1);
  const before = await image.boundingBox();
  await page.mouse.move(700, 500);
  await page.mouse.down();
  await page.mouse.move(600, 450, { steps: 4 });
  await page.mouse.up();
  const after = await image.boundingBox();
  expect(Math.round(after!.x - before!.x)).toBe(-100);
  await expect(stage(page)).toHaveAttribute('data-zoomed', 'true');
  await page.mouse.click(600, 450);
  await expect.poll(width).toBeCloseTo(fitted, 0);

  await page.mouse.wheel(0, -400);
  await expect.poll(width).toBeGreaterThan(fitted * 1.5);
  await page.keyboard.press('0');
  await expect.poll(width).toBeCloseTo(fitted, 0);
  await page.keyboard.press('z');
  await expect(stage(page)).toHaveAttribute('data-zoomed', 'true');
  // The next capture starts fitted.
  await page.keyboard.press('ArrowRight');
  await expect(position(page, 8)).toBeVisible();
  await expect(stage(page)).toHaveAttribute('data-zoomed', 'false');
});

test('swipe steps, pinch and double-tap zoom, swiping down closes', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'mobile', 'touch only');
  await app(page, '/games/1');
  await page.getByRole('img', { name: 'frame-2.png', exact: true }).tap();
  await expect(position(page, 2)).toBeVisible();
  const client = await page.context().newCDPSession(page);
  const touch = async (type: 'touchStart' | 'touchMove' | 'touchEnd', points: Array<[number, number]>) => {
    await client.send('Input.dispatchTouchEvent', { type, touchPoints: points.map(([x, y], id) => ({ x, y, id })) });
  };
  const swipe = async (from: [number, number], to: [number, number]) => {
    await touch('touchStart', [from]);
    for (let i = 1; i <= 5; i++) {
      await touch('touchMove', [[from[0] + ((to[0] - from[0]) * i) / 5, from[1] + ((to[1] - from[1]) * i) / 5]]);
    }
    await touch('touchEnd', []);
  };

  await swipe([300, 450], [80, 460]);
  await expect(position(page, 3)).toBeVisible();
  await swipe([80, 450], [300, 460]);
  await expect(position(page, 2)).toBeVisible();

  await touch('touchStart', [[180, 450], [230, 450]]);
  for (let i = 1; i <= 5; i++) await touch('touchMove', [[180 - i * 20, 450], [230 + i * 20, 450]]);
  await touch('touchEnd', []);
  await expect(stage(page)).toHaveAttribute('data-zoomed', 'true');
  // Zoomed in, a swipe looks around instead of stepping.
  await swipe([300, 450], [80, 460]);
  await expect(position(page, 2)).toBeVisible();

  const image = stage(page).getByRole('img');
  await image.tap();
  await image.tap();
  await expect(stage(page)).toHaveAttribute('data-zoomed', 'false');

  await swipe([200, 400], [205, 640]);
  await expect(position(page, 2)).toHaveCount(0);
  await expect(page).toHaveURL(/\/games\/1$/);
});

test('the public gallery opens captures by address too', async ({ page }) => {
  await app(page, '/gallery/games/1?capture=200');
  await expect(position(page, 200)).toBeVisible();
  await page.keyboard.press('ArrowRight');
  await expect(position(page, 201)).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/\/gallery\/games\/1$/);
  await page.getByRole('img', { name: 'frame-1.png', exact: true }).click();
  await expect(position(page, 1)).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/gallery\/games\/1$/);
  await expect(position(page, 1)).toHaveCount(0);
});
