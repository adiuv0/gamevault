import { test, expect, type Page } from '@playwright/test';

const pixel = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC', 'base64');
const DAY = 86_400_000;
const iso = (offset: number) => new Date(Date.now() + offset).toISOString().replace(/\.\d+Z/, 'Z');

const game = (id: number, name: string, count: number) => ({
  id, name, folder_name: name, screenshot_count: count, is_public: false, cover_image_path: null,
  created_at: iso(-DAY), updated_at: iso(-DAY),
});

function trashItem(id: number, change: object = {}) {
  return {
    id, kind: 'game', game_id: id, game_name: `Deleted ${id}`, deleted_at: iso(-DAY), expires_at: iso(29 * DAY - 60_000),
    capture_count: 70, file_count: 90, size_bytes: 5 * 1024 * 1024, previews: [1, 2, 3], ...change,
  };
}

/** A library of one game, and three deletes in the trash. */
async function server(page: Page) {
  let games = [game(1, 'Portal 2', 12)];
  let trash = [
    trashItem(10),
    trashItem(11, { kind: 'file', game_name: 'Hades', capture_count: 1, file_count: 1 }),
    trashItem(12, { kind: 'captures', game_name: 'Celeste', capture_count: 1, file_count: 2, expires_at: iso(DAY / 2) }),
  ];
  const calls: string[] = [];
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    if (!path.startsWith('/api/')) return route.continue();
    if (/\/(thumb|preview|image|full|cover)(\/|$)/.test(path)) {
      return route.fulfill({ contentType: 'image/png', body: pixel });
    }
    if (method !== 'GET') calls.push(`${method} ${path.replace('/api', '')} ${request.postData() ?? ''}`.trim());
    const id = Number(path.split('/')[3]);
    let status = 200;
    let body: unknown = {};
    if (path.endsWith('/auth/verify')) body = { authenticated: true, auth_disabled: true, setup_required: false };
    else if (path === '/api/games' && method === 'POST') {
      const name: string = request.postDataJSON().name;
      const back = name.toLowerCase() === 'deleted 10';
      const added = game(back ? 10 : 50, name, back ? 70 : 0);
      if (back) trash = trash.filter((item) => item.id !== 10);
      games = [...games, added];
      body = { ...added, restored_captures: back ? 70 : 0 };
    } else if (path === '/api/games') body = { games, total: games.length };
    else if (/^\/api\/games\/\d+$/.test(path) && method === 'DELETE') {
      games = games.filter((entry) => entry.id !== id);
      body = { game_name: 'Portal 2', deleted_captures: 12, deleted_files: 12, trash_ids: [20] };
    } else if (/^\/api\/games\/\d+$/.test(path)) body = games.find((entry) => entry.id === id) ?? game(id, 'Portal 2', 12);
    else if (/\/games\/\d+\/screenshots$/.test(path)) body = { screenshots: [], total: 0, next_cursor: null };
    else if (path === '/api/trash') {
      if (method === 'DELETE') trash = [];
      body = { items: trash, keep_days: 30, deleted: 3 };
    } else if (/\/captures$/.test(path)) {
      const offset = Number(url.searchParams.get('offset'));
      body = {
        captures: Array.from({ length: Math.min(60, 70 - offset) }, (_, i) => ({
          capture_key: offset + i + 1, file_id: offset + i + 1, file_count: 1, filename: `old-${offset + i + 1}.jpg`, taken_at: null,
        })),
      };
    } else if (/\/restore$/.test(path)) {
      const only: number[] | undefined = request.postData() ? request.postDataJSON().captures : undefined;
      const item = trash.find((entry) => entry.id === id);
      if (id === 12) {
        status = 409;
        body = { detail: "The original files aren't in the library folder" };
      } else {
        if (id === 20) games = [game(1, 'Portal 2', 12), ...games];
        if (item && only) Object.assign(item, { kind: 'captures', capture_count: item.capture_count - only.length });
        else trash = trash.filter((entry) => entry.id !== id);
        body = {
          game_id: id === 20 ? 1 : id, game_name: item?.game_name ?? 'Portal 2', restored_files: 1,
          restored_captures: only?.length ?? item?.capture_count ?? 12, already_there: 0, missing_files: 0,
        };
      }
    } else if (/^\/api\/trash\/\d+$/.test(path)) {
      trash = trash.filter((item) => item.id !== id);
      body = { deleted: 1, removed_from_disk: 2 };
    }
    await route.fulfill({ status, json: body });
  });
  return calls;
}

test('a deleted game can be brought back right from the library', async ({ page }) => {
  const calls = await server(page);
  await page.goto('/games/1');
  await page.getByRole('button', { name: 'Delete game' }).click();
  await expect(page.getByText('You can bring it back for 30 days.')).toBeVisible();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByText('Portal 2 is in the trash.')).toBeVisible();
  await expect(page.getByText('No games yet')).toBeVisible();

  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByText('12 captures are back in Portal 2.')).toBeVisible();
  await expect(page.getByText('No games yet')).toHaveCount(0);
  await page.getByRole('link', { name: 'Open the game' }).click();
  await expect(page).toHaveURL(/\/games\/1$/);
  await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0);
  expect(calls).toEqual(['DELETE /games/1', 'POST /trash/20/restore']);
});

test('adding a deleted game again says that its captures came back', async ({ page }) => {
  await server(page);
  await page.goto('/');
  await page.getByRole('button', { name: 'Add Game' }).click();
  await page.getByPlaceholder('Game name...').fill('Deleted 10');
  await page.getByRole('button', { name: 'Create' }).click();
  await expect(page.getByText("Deleted 10 was in the trash. It's back with 70 captures.")).toBeVisible();
});

test('the trash restores all or some of a delete, and empties for good', async ({ page }, testInfo) => {
  const calls = await server(page);
  await page.goto('/trash');
  const deletedGame = page.getByRole('listitem', { name: /^Deleted 10/ });
  await expect(deletedGame).toContainText('Whole game, 70 captures');
  await expect(deletedGame).toContainText('29 days left');
  await expect(page.getByRole('listitem', { name: /^Hades/ })).toContainText('One file of a capture');
  await expect(page.getByRole('listitem', { name: /^Celeste/ })).toContainText('1 day left');

  // Pick two captures, one from the second page.
  await deletedGame.getByRole('button', { name: 'Choose' }).click();
  await deletedGame.getByRole('button', { name: 'old-3.jpg' }).click();
  await deletedGame.getByRole('button', { name: 'Load more' }).click();
  await deletedGame.getByRole('button', { name: 'old-65.jpg' }).click();
  await page.screenshot({ path: testInfo.outputPath('choosing.png') });
  await deletedGame.getByRole('button', { name: 'Restore 2 captures' }).click();
  await expect(page.getByText('2 captures are back in Deleted 10.')).toBeVisible();
  await expect(deletedGame).toContainText('68 captures');

  // Originals that aren't there: the reason shows next to the item, which stays.
  const celeste = page.getByRole('listitem', { name: /^Celeste/ });
  await celeste.getByRole('button', { name: 'Restore' }).click();
  await expect(celeste.getByRole('alert')).toContainText("aren't in the library folder");

  await page.getByRole('button', { name: /^Empty trash/ }).click();
  const dialog = page.getByRole('dialog', { name: 'Empty the trash?' });
  await expect(dialog).toContainText("can't be undone");
  await dialog.getByRole('button', { name: 'Delete for good' }).click();
  await expect(page.getByText('The trash is empty')).toBeVisible();
  expect(calls).toEqual([
    'POST /trash/10/restore {"captures":[3,65]}', 'POST /trash/12/restore', 'DELETE /trash',
  ]);
});

test('the message goes away by itself, but not while the pointer is on it', async ({ page, isMobile }) => {
  test.skip(isMobile, 'Needs a mouse');
  await server(page);
  await page.clock.install();
  await page.goto('/games/1');
  await page.getByRole('button', { name: 'Delete game' }).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  const message = page.getByText('Portal 2 is in the trash.');
  await message.hover();
  await page.clock.runFor(30_000);
  await expect(message).toBeVisible();
  await page.mouse.move(5, 5);
  await page.clock.runFor(11_000);
  await expect(message).toHaveCount(0);
});
