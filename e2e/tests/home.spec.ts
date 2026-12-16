import { expect, test } from './support/fixtures';

// A uid of its own per test: the server is shared by the whole run, though the roles a login
// grants are kept in that login's session alone (see e2e_login in app/client/routes.py).

test('somebody signed out is offered a sign-in', async ({ page }) => {
  await page.goto('/');

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Roster');
  await expect(page.getByRole('link', { name: 'Sign in' }).first()).toBeVisible();
  await expect(page.getByTestId('role-summary')).toHaveCount(0);
});

test('a reader who signs in sees every body by kind, and reaches its page', async ({ page }) => {
  await page.goto('/e2e/login/liam');

  await expect(page).toHaveURL(/\/$/);
  // drawn by the island, so this also says the bundle loaded and ran under the CSP
  await expect(page.getByTestId('role-summary')).toHaveText(/Signed in as liam/);
  await expect(page.getByRole('heading', { level: 2 })).toHaveText([
    'The board',
    'Executive officers',
    'Additional officers',
    'Board committees',
    "President's committees",
    'Project Management Committees'
  ]);
  const pmcs = page.getByRole('region', { name: 'Project Management Committees' });
  // named as committee-info writes them: the directory the e2e server answers for has no names
  await expect(pmcs.getByRole('row', { name: /Arbustum/ })).toContainText('Brian Torphic');

  await page.screenshot({ path: 'screenshots/home-bodies.png', fullPage: true });

  await pmcs.getByRole('link', { name: 'Arbustum' }).click();
  await expect(page).toHaveURL(/\/bodies\/arbustum$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Arbustum');
});
