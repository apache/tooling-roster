import { expect, test } from './support/fixtures';

// A person's page (person.html): named by the server, and what they are on drawn by the island from the roster's
// route - over the fixture's files, with nothing published by the board records feed (e2e/serve.py). The directory
// is never asked for its pages: the config says where they are (e2e/e2e-config.yaml), and the page links there.

test("a body's chair is linked to their page, which lists what they are on and where their groups are", async ({
  page
}) => {
  await page.goto('/e2e/login/jorn');
  await page.goto('/bodies/arbustum');

  const chair = page.getByTestId('body-facts').getByRole('link', { name: /Brian Torphic/ });
  // the person block is a link, and says so under the pointer: the name underlined (design book §07)
  await expect(chair.locator('.bat-person-name')).toHaveCSS('text-decoration-line', 'none');
  await chair.hover();
  await expect(chair.locator('.bat-person-name')).toHaveCSS('text-decoration-line', 'underline');
  await chair.click();

  await expect(page).toHaveURL(/\/people\/bt$/);
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Brian Torphic');
  const pmcs = page.getByRole('region', { name: 'PMCs' });
  await expect(pmcs.getByRole('row', { name: /Arbustum/ })).toContainText('Chair');
  await expect(pmcs.getByRole('link', { name: 'Arbustum' })).toHaveAttribute('href', '/bodies/arbustum');
  await expect(page.getByRole('region', { name: 'In LDAP' }).getByRole('link')).toHaveAttribute(
    'href',
    'https://directory.example.org/people/bt'
  );
  await expect(page.getByText(/Could not/)).toHaveCount(0);

  await page.screenshot({ path: 'screenshots/person.png', fullPage: true });
});

test("a person on a body's list is linked to their page", async ({ page }) => {
  await page.goto('/e2e/login/jorn');
  await page.goto('/bodies/arbustum');

  const pmc = page.getByRole('region', { name: 'PMC' });
  await pmc.getByRole('link', { name: /Brian Torphic/ }).click();

  await expect(page).toHaveURL(/\/people\/bt$/);
  await expect(page.locator('#roster-person-summary')).toBeVisible();
});

test('a uid the roster and the directory do not know is the house 404', async ({ page }) => {
  await page.goto('/e2e/login/eivor');
  const response = await page.goto('/people/zz-nobody');

  expect(response?.status()).toBe(404);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Not found');
});
