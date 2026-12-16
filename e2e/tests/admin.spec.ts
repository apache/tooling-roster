import { expect, test } from './support/fixtures';

// The admin pages are Admin's alone: the Tooling PMC and infra root, who keep the tool running and
// read nothing of the roster itself.

test('an admin reaches the server status and the data browser from the sidebar', async ({ page }) => {
  await page.goto('/e2e/login/admin-browser?roles=admin');
  const sidebar = page.getByRole('navigation', { name: 'Main' });

  await sidebar.getByRole('link', { name: 'Server status' }).click();
  await expect(page).toHaveURL(/\/admin\/server-status$/);
  await expect(page.getByTestId('server-status')).toBeVisible();

  await sidebar.getByRole('link', { name: 'Data browser' }).click();
  await expect(page).toHaveURL(/\/admin\/data$/);
  // the roster's tables, without the columns that name people; the invitations name people throughout, and are not browsed
  await expect(page.getByRole('navigation', { name: 'Tables' }).getByRole('link', { name: 'rosterbody' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'invitation' })).toHaveCount(0);

  await page.screenshot({ path: 'screenshots/admin-data.png', fullPage: true });
});

test('a secretary has no server status link, and is refused the admin pages', async ({ page }) => {
  await page.goto('/e2e/login/admin-secretary?roles=secretary');

  // only somebody holding a role is shown the Documentation link: the role was granted
  await expect(page.getByRole('link', { name: 'Documentation' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Server status' })).toHaveCount(0);
  for (const path of ['/admin/server-status', '/admin/data']) {
    const response = await page.goto(path);
    expect(response?.status()).toBe(403);
  }
});
