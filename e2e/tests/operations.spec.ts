import { expect, test } from "./support/fixtures";

// The roster's operations page (/admin/roster), an admin's alone: the round trip of committee-info and reading the
// files again, reporter's history, and the import of the reporting lines. Over the fixture's working copy and the
// board records feed's stub, which publishes nothing (e2e/serve.py). Reporter's history is fetched from
// reporter.apache.org, which the suite does not reach: pytest asks what its button answers.

test("an admin reads the files again from the sidebar, and the page says what it did", async ({
  page,
}) => {
  await page.goto("/e2e/login/admin-ops?roles=admin");
  await page.goto("/");
  await page.getByRole("link", { name: "Roster operations" }).click();

  await expect(page).toHaveURL(/\/admin\/roster$/);
  await expect(page.locator("h1")).toHaveText("Roster operations");
  for (const card of [
    "committee-info's round trip",
    "Decisions behind committee-info edits",
    "Reporter's history",
    "Reporting lines",
  ]) {
    await expect(page.getByRole("region", { name: card })).toBeVisible();
  }

  await page.getByRole("button", { name: "Read the files again" }).click();

  await expect(page.getByRole("status")).toContainText("Read the files again.");
  const roundTrip = page.getByRole("region", {
    name: "committee-info's round trip",
  });
  await expect(roundTrip).toContainText("As of");
  await page.screenshot({
    path: "screenshots/roster-operations.png",
    fullPage: true,
  });
});

test("an admin looks again for the decisions behind the edits, and the page says what it did", async ({
  page,
}) => {
  await page.goto("/e2e/login/admin-ops?roles=admin");
  await page.goto("/admin/roster");

  await page.getByRole("button", { name: "Look again for decisions" }).click();

  // two of the three rows the e2e server keeps are of the last year, and the feed's stub still answers the one decision
  await expect(page.getByRole("status")).toContainText(
    "Looked again at 2 rows of the last year: none changed.",
  );
});

test("an admin sees what the import of the reporting lines would do, and runs it", async ({
  page,
}) => {
  await page.goto("/e2e/login/admin-ops?roles=admin");
  await page.goto("/admin/roster");
  await page.getByRole("link", { name: "See what it would do" }).click();

  await expect(page).toHaveURL(/\/admin\/roster\/reporting-lines$/);
  await expect(page.locator("#reporting-lines")).toBeVisible();
  await page.screenshot({
    path: "screenshots/roster-reporting-lines.png",
    fullPage: true,
  });

  await page.getByRole("button", { name: "Import reporting lines" }).click();

  await expect(page.locator("#import-result")).toContainText("Imported:");
  await expect(
    page.getByRole("button", { name: "Import reporting lines" }),
  ).toHaveCount(0);
});

test("somebody who is not an admin is refused the page", async ({ page }) => {
  await page.goto("/e2e/login/jorn?roles=secretary");
  const response = await page.goto("/admin/roster");

  expect(response?.status()).toBe(403);
});
