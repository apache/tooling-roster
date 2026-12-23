import { expect, test } from './support/fixtures';

// The read-only switch (app/read_only.py): an admin makes the roster read-only on /admin/banner, every page then
// says so and why, and the admin switches it back.

// The suite shares one server: whatever this test did, the roster is left writable for the specs after it.
test.afterEach(async ({ page }) => {
  await page.goto('/e2e/login/admin-banner?roles=admin');
  await page.goto('/admin/banner');
  await page.getByRole('button', { name: 'Clear the banner' }).click();
  await expect(page.getByTestId('banner-state')).toContainText('writable');
});

test('an admin makes the roster read-only, every page says why, and the admin switches it back', async ({ page }) => {
  await page.goto('/e2e/login/admin-banner?roles=admin');
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Banner and read-only' }).click();
  await expect(page).toHaveURL(/\/admin\/banner$/);
  await expect(page.getByTestId('banner-state')).toContainText('writable');

  const reason = 'Copying the database of the roster to a new host; back at 14:00 UTC.';
  await page.getByLabel('Message').fill(reason);
  await page.getByLabel('Make the roster read-only').check();
  await page.getByRole('button', { name: 'Save the banner' }).click();

  await expect(page.getByTestId('banner-state')).toContainText('read-only');
  await page.goto('/admin/server-status');
  const banner = page.locator('#site-banner');
  await expect(banner).toContainText('Read-only.');
  await expect(banner).toContainText(reason);
  await expect(page.getByTestId('server-status')).toContainText('yes, by the banner');
  await page.screenshot({ path: 'screenshots/read-only.png', fullPage: false });

  await page.goto('/admin/banner');
  await page.screenshot({ path: 'screenshots/read-only-banner-page.png', fullPage: true });
  await page.getByRole('button', { name: 'Clear the banner' }).click();
  await expect(page.getByTestId('banner-state')).toContainText('writable');
  await expect(page.locator('#site-banner')).toHaveCount(0);
});
