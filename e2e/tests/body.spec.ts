import { expect, test } from './support/fixtures';

// A body's page (body.html): its facts drawn by the server, and its lists and history by the islands, from the
// roster's routes - over the fixture's files, with nothing published by the board records feed (e2e/serve.py). Each
// reader is somebody committee-info names, whom the directory knows, as a committer is.

test("a PMC's page says who chairs it, and lists its PMC, its committers and its history", async ({ page }) => {
  await page.goto('/e2e/login/jorn');
  await page.goto('/bodies/arbustum');

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Arbustum');
  const facts = page.getByTestId('body-facts');
  await expect(facts).toContainText('Chair');
  await expect(facts).toContainText('Brian Torphic');

  const pmc = page.getByRole('region', { name: 'PMC' });
  // drawn by the island from the record: the chair is on the PMC, and says so
  await expect(pmc.getByRole('row', { name: /Brian Torphic/ })).toContainText('Chair');
  await expect(page.getByRole('region', { name: 'Committers' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'History' })).toContainText('committee-info.txt');
  // every island answered: none says what it could not read
  await expect(page.getByText(/Could not/)).toHaveCount(0);

  await page.screenshot({ path: 'screenshots/body-pmc.png', fullPage: true });
});

test("an office's page says who holds it, and has no committers", async ({ page }) => {
  await page.goto('/e2e/login/kaz');
  await page.goto('/bodies/treasurer');

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Treasurer');
  await expect(page.getByTestId('body-facts')).toContainText('Holder');
  await expect(page.getByTestId('body-facts')).toContainText('Kurt McCullough');
  await expect(page.getByRole('region', { name: 'Committers' })).toHaveCount(0);
});

test('a body the roster does not hold is the house 404', async ({ page }) => {
  await page.goto('/e2e/login/eivor');
  const response = await page.goto('/bodies/zz-nobody');

  expect(response?.status()).toBe(404);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Not found');
});
