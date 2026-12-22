import { expect, test } from './support/fixtures';

// /admin/server-log reads the suite's own log (e2e-config.yaml, `logging.file`): filtered by level and text before
// it is cut into pages, the filter in the address, and no script on the page. Paging over many entries and every
// file is tests/test_server_log.py's.

test('an admin filters the server log, and a filter that matches nothing offers the clear', async ({ page }) => {
  await page.goto('/e2e/login/admin-logs?roles=admin');
  await page.goto('/admin/server-log');

  const summary = page.getByTestId('log-summary');
  await expect(summary).toContainText(/Entries 1 to \d+ of \d+, the newest first/);
  await page.screenshot({ path: 'screenshots/server-log.png', fullPage: false });

  await page.getByLabel('Level').selectOption('warning');
  await page.getByLabel('Message contains').fill('no entry says this');
  await page.getByRole('button', { name: 'Show' }).click();
  await expect(page).toHaveURL(/[?&]level=warning(&|$)/);
  await expect(summary).toContainText('No entry matches the filter.');

  await summary.getByRole('link', { name: 'Clear the filter' }).click();
  await expect(page).not.toHaveURL(/q=|level=/);
  await expect(summary).toContainText(/Entries 1 to \d+ of \d+/);
});

test('a page size the page does not offer is refused, not served', async ({ page }) => {
  await page.goto('/e2e/login/admin-logs?roles=admin');

  const response = await page.goto('/admin/server-log?size=1000000');

  expect(response?.status()).toBe(400);
});
