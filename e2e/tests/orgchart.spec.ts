import { expect, test, type Locator, type Page } from './support/fixtures';

// The org chart at /orgchart: whom each office and committee reports to, for anybody, signed in or not. How the
// tree is built is the server's (tests/roster/test_orgchart_page.py); this is what a reader sees. W3C Relations has
// no line on record in the fixture, so it is in the section of its own. Before the record is first read the page is
// a 503, which pytest asks: here another spec may have read it first.

const PHONE = { width: 390, height: 844 };
const TABLET = { width: 768, height: 1024 };
const DESKTOP = { width: 1440, height: 900 };

const sidewaysOverflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

/** A body's own row, not what is listed under it. */
const row = (scope: Locator, id: string) => scope.locator(`li[data-orgchart-body="${id}"] > .bat-orgchart-node`);

/** The row of `id` where it is listed directly under `parent`: in its list, not in a list further down. */
const child = (scope: Locator, parent: string, id: string) =>
  scope.locator(
    `li[data-orgchart-body="${parent}"] > .bat-orgchart-children > ul > li[data-orgchart-body="${id}"] > .bat-orgchart-node`
  );

const tree = (page: Page) => page.getByRole('region', { name: 'Reporting lines' });
const apart = (page: Page) => page.getByRole('region', { name: 'Reporting line not on record' });

/** The record read, as a signed-in read makes the roster read it, and the reader signed out again. */
async function readTheRecordThenSignOut(page: Page) {
  await page.goto('/e2e/login/jorn');
  expect((await page.request.get('/api/roster/record')).status()).toBe(200);
  await page.context().clearCookies();
}

test('a reader who is not signed in sees each office under the one it reports to', async ({ page }) => {
  await readTheRecordThenSignOut(page);
  await page.setViewportSize(DESKTOP);

  const response = await page.goto('/orgchart');
  expect(response?.status()).toBe(200);

  await expect(row(tree(page), 'board')).toContainText('Board of Directors');
  await expect(row(tree(page), 'board')).toContainText('Elected by the Members of the Foundation.');
  // a President's committee, under the President by its kind
  await expect(child(tree(page), 'president', 'brand')).toContainText('Brand Management');
  // each body linked to its page, and its holder to the roster's page of them (§07, inline)
  await expect(row(tree(page), 'president').getByRole('link', { name: 'President', exact: true })).toHaveAttribute(
    'href',
    '/bodies/president'
  );
  await expect(row(tree(page), 'president').locator('.bat-orgchart-holder a')).toHaveAttribute('href', '/people/jorn');
  // the PMCs, where a reader who is not signed in can open them, leaving the roster (§09)
  const pmcs = tree(page).locator('#orgchart-pmcs');
  await expect(pmcs).toContainText('project management committees report to the board too.');
  const projects = pmcs.getByRole('link', { name: 'projects.apache.org lists them' });
  await expect(projects).toHaveAttribute('href', 'https://projects.apache.org/committees.html');
  await expect(projects).toHaveAttribute('rel', 'noopener');

  // W3C Relations has no line on record: apart, with the reason
  await expect(row(apart(page), 'w3crelations')).toContainText(
    'No board resolution on record says whom it reports to.'
  );
  await expect(tree(page).getByText('W3C Relations', { exact: true })).toHaveCount(0);
  // nothing links out to a board history, which the roster cannot work out
  await expect(page.getByText('Board history')).toHaveCount(0);

  await page.screenshot({ path: 'screenshots/orgchart-desktop.png', fullPage: true });
});

test('the sidebar leads to the chart, and a signed-in reader is sent to the home page for the PMCs', async ({
  page
}) => {
  await page.goto('/e2e/login/jorn');
  expect((await page.request.get('/api/roster/record')).status()).toBe(200);
  await page.goto('/');
  await page.getByRole('link', { name: 'Org chart' }).click();

  await expect(page).toHaveURL(/\/orgchart$/);
  await expect(page.locator('h1')).toHaveText('Org Chart');
  await expect(tree(page).locator('#orgchart-pmcs').getByRole('link', { name: "The roster's home page" })).toHaveAttribute(
    'href',
    '/'
  );

  await row(tree(page), 'treasurer').getByRole('link', { name: 'Treasurer', exact: true }).click();
  await expect(page).toHaveURL(/\/bodies\/treasurer$/);
});

for (const [name, size] of [
  ['phone', PHONE],
  ['tablet', TABLET]
] as const) {
  test(`on a ${name} the chart fits the screen`, async ({ page }) => {
    await readTheRecordThenSignOut(page);
    await page.setViewportSize(size);
    await page.goto('/orgchart');
    await expect(row(tree(page), 'president')).toBeVisible();

    expect(await sidewaysOverflow(page)).toBeLessThanOrEqual(0);
    if (name === 'phone') {
      // a touch target is 44px below 768 (§18): the body's name, and its holder
      const brand = child(tree(page), 'president', 'brand');
      for (const link of [brand.getByRole('link', { name: 'Brand Management' }), brand.locator('.bat-orgchart-holder a')]) {
        expect((await link.boundingBox())?.height).toBeGreaterThanOrEqual(44);
      }
    }
    await page.screenshot({ path: `screenshots/orgchart-${name}.png`, fullPage: true });
  });
}
