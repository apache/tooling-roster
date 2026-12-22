import { expect, test } from "./support/fixtures";

// What the roster read back from committee-info (/readbacks), the Secretary's and an admin's: the three rows
// e2e/serve.py keeps, newest first, each beside the decision found for it or the reason there is none.

test("a secretary follows the link and reads each edit beside its decision", async ({
  page,
}) => {
  await page.goto("/e2e/login/rb-secretary?roles=secretary");
  await page.goto("/");
  await page.getByRole("link", { name: "Committee-info edits" }).click();

  await expect(page).toHaveURL(/\/readbacks$/);
  const rows = page.locator("#roster-readbacks-table tbody tr");
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toContainText("Arbustum");
  await expect(rows.nth(0)).toContainText(
    "Change the Apache Arbustum Project Chair",
  );
  // named as committee-info writes them, which is what the e2e directory leaves the roster
  await expect(
    rows.nth(0).getByRole("link", { name: "Brian Torphic" }),
  ).toHaveAttribute("href", "/people/bt");
  await expect(rows.nth(1)).toContainText("No resolution found");
  // read over a year ago while the decisions could not be read: looking again does not reach it
  await expect(rows.nth(2)).toContainText("Not checked");

  await page.screenshot({
    path: "screenshots/roster-readbacks.png",
    fullPage: true,
  });
});

test("an admin has the page too", async ({ page }) => {
  await page.goto("/e2e/login/rb-admin?roles=admin");

  const response = await page.goto("/readbacks");
  expect(response?.status()).toBe(200);
  await expect(page.locator("#roster-readbacks-table tbody tr")).toHaveCount(3);
});

test("somebody with neither role has no link, and is refused the page", async ({
  page,
}) => {
  await page.goto("/e2e/login/rb-member");

  await expect(
    page.getByRole("link", { name: "Committee-info edits" }),
  ).toHaveCount(0);
  const response = await page.goto("/readbacks");
  expect(response?.status()).toBe(403);
});
