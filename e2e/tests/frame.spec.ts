import { expect, test } from './support/fixtures';

// The page frame BAT has (design book chapter 12 and 18): a sidebar that narrows to a rail at large
// widths and remembers it, and a drawer behind a menu button below them.

test('the sidebar narrows to a rail, and stays narrow on every page', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/e2e/login/frame-admin?roles=admin');

  const sidebar = page.getByRole('navigation', { name: 'Main' });
  await expect(sidebar.getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page');
  await expect(sidebar.getByText('Administration')).toBeVisible();
  await page.screenshot({ path: 'screenshots/frame-desktop.png', fullPage: true });

  // narrowed on a page below /admin, so that a cookie scoped to that path would not reach Home
  await sidebar.getByRole('link', { name: 'Server status' }).click();
  await expect(page).toHaveURL(/\/admin\/server-status$/);
  await sidebar.getByRole('button', { name: 'Narrow the sidebar' }).click();
  await expect(sidebar).toHaveClass(/\bcollapsed\b/);
  // the labels fade rather than leave, so the rail is what is visible: a link's icon alone
  await expect(sidebar.getByText('Administration')).toBeHidden();
  await expect(sidebar.getByRole('button', { name: 'Widen the sidebar' })).toBeVisible();

  await sidebar.getByRole('link', { name: 'Home' }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole('navigation', { name: 'Main' })).toHaveClass(/\bcollapsed\b/);
  await expect(page.getByRole('button', { name: 'Widen the sidebar' })).toBeVisible();

  // the rail is a choice for a wide screen: on a phone the same reader's drawer has its words
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Menu' }).click();
  await expect(sidebar.getByRole('link', { name: 'Sign out' })).toBeVisible();
  await expect(sidebar.getByText('Administration')).toBeVisible();
});

test('on a phone the sidebar is a drawer behind the menu button', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/e2e/login/frame-phone?roles=secretary');

  const sidebar = page.getByRole('navigation', { name: 'Main' });
  const menu = page.getByRole('button', { name: 'Menu' });
  await expect(menu).toHaveAttribute('aria-expanded', 'false');
  await expect(sidebar).not.toBeInViewport();
  // the drawer covers the page rather than standing beside it: the column starts at the edge
  expect((await page.locator('.main-container').boundingBox())?.x).toBe(0);
  // closed, its links are no stops for the keyboard: the first stop is the menu button
  await page.keyboard.press('Tab');
  await expect(menu).toBeFocused();
  await page.screenshot({ path: 'screenshots/frame-phone.png' });

  await menu.click();
  await expect(menu).toHaveAttribute('aria-expanded', 'true');
  await expect(sidebar).toBeInViewport();
  await expect(sidebar.getByRole('link', { name: 'Home' })).toBeFocused();
  await expect(sidebar.getByRole('link', { name: 'Documentation' })).toBeVisible();
  // the drawer slides in over --bat-move: take the picture once it is there
  await expect(sidebar).toHaveCSS('transform', 'none');
  await page.screenshot({ path: 'screenshots/frame-phone-drawer.png' });

  await page.keyboard.press('Escape');
  await expect(menu).toHaveAttribute('aria-expanded', 'false');
  await expect(menu).toBeFocused();
  await expect(sidebar).not.toBeInViewport();
});

test('the frame takes the dark palette the machine asks for', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/e2e/login/frame-dark?roles=admin');

  await expect(page.locator('html')).toHaveAttribute('data-bs-theme', 'dark');
  // --bat-paper in the dark theme, #141219: the token reached the page, not Bootstrap's own dark grey
  await expect(page.locator('.main-container')).toHaveCSS('background-color', 'rgb(20, 18, 25)');
  await page.screenshot({ path: 'screenshots/frame-dark.png', fullPage: true });
});

// The footer states the build (app/version.py): read from git, its version links the commit it names in this
// repository. The suite's own container copies the tree without .git, and there it is "undefined", with no link
// that would 404.
test('the footer states the version of the build, linked to its commit where there is one', async ({ page }) => {
  await page.goto('/');

  const version = page.locator('footer #service-version');
  const text = (await version.textContent())?.trim() ?? '';
  if (text === 'undefined') {
    await expect(version.getByRole('link')).toHaveCount(0);
  } else {
    expect(text, 'a version read from git').toMatch(/^v\d+\.\d+\.\d+(?:\.dev\d+-[0-9a-f]+)?(?:\+dirty)?$/);
    // a version between tags names its commit; one at a tag does not, and links whichever commit it is
    const named = /\.dev\d+-([0-9a-f]+)/.exec(text)?.[1];
    await expect(version.getByRole('link', { name: text })).toHaveAttribute(
      'href',
      named
        ? `https://github.com/apache/tooling-roster/commit/${named}`
        : /^https:\/\/github\.com\/apache\/tooling-roster\/commit\/[0-9a-f]+$/,
    );
  }
  await page.locator('footer').screenshot({ path: 'screenshots/footer-version.png' });
});
