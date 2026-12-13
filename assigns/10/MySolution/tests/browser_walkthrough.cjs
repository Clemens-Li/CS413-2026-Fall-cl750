// Run against a disposable studio instance. This creates an account and library records.
const { chromium } = require("playwright-core");
const { randomBytes } = require("node:crypto");
const assert = require("node:assert/strict");

async function demonstrate() {
  const base = process.argv[2];
  if (!base) throw new Error("Pass the URL of a disposable studio instance.");
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const username = "demo-" + randomBytes(5).toString("hex");
    const password = randomBytes(24).toString("base64url");
    const message = text => page.locator("#message").filter({ hasText: text }).waitFor();
    await page.goto(base + "/register");
    await page.fill("#auth-username", username);
    await page.fill("#auth-password", password);
    await page.click("#register");
    await message("Registration request accepted");
    await page.click("#signin");
    await message("Signed in.");
    await page.reload();
    await page.getByText("Signed in as " + username).waitFor();
    await page.fill("#program-name", "addition");
    await page.fill("#program-source", "20 + 22");
    await page.click("#save-program");
    await message("Program saved.");
    await page.click("[data-program]");
    await message("Program loaded");
    assert.equal(await page.inputValue("#program-source"), "20 + 22");

    await page.fill("#program-source", "21 + 21");
    await page.fill("#collection-name", "arithmetic");
    await page.fill("#case-name", "sum");
    await page.fill("#case-source", "20 + 22");
    await page.fill("#expected-value", "42");
    const other = await context.newPage();
    await other.goto(base);
    await other.click("#logout");
    await other.getByText("Signed out.", {exact:false}).waitFor();
    const rejected = page.waitForResponse(r => r.url().includes("/api/v1/programs/") && r.status() === 401);
    await page.click("#save-program");
    await rejected;
    await page.locator("#auth-panel").waitFor();
    assert.equal(await page.locator(".layout").isVisible(), false);
    await page.fill("#auth-password", password);
    await page.fill("#auth-username", username);
    await page.click("#signin");
    await message("Signed in.");
    assert.equal(await page.inputValue("#program-source"), "21 + 21");
    assert.equal(await page.inputValue("#collection-name"), "arithmetic");
    assert.equal(await page.inputValue("#case-source"), "20 + 22");
    await page.click("#save-program");
    await message("Program saved.");
    await page.click("#add-case");
    await message("Case added.");
    await page.fill("#case-name", "malformed");
    await page.fill("#case-source", "if then");
    await page.selectOption("#expected-kind", "syntax");
    await page.click("#add-case");
    await page.locator("[data-edit-case]").nth(1).waitFor();
    await page.click("#run-collection");
    await message("Finished: 2/2 passed");
    const results = await page.locator("#run-results .pass").allInnerTexts();
    assert.equal(results.length, 2);
    assert.match(results[0], /case \S+[\s\S]*Returned 42[\s\S]*20 \+ 22/);
    assert.match(results[1], /case \S+[\s\S]*expected syntax error[\s\S]*if then/);
    console.log("PASS registration, reload, 401 draft recovery, saved program and both real RPC cases");

    // Pause delivery of the second real request, then change the saved case.
    let release, reached;
    const unblock = new Promise(resolve => { release = resolve; });
    const waiting = new Promise(resolve => { reached = resolve; });
    await page.route("**/rpc", async route => {
      if (route.request().postDataJSON().params.source === "if then") {
        reached();
        await unblock;
      }
      await route.continue();
    });
    await page.click("#run-collection");
    await Promise.race([waiting, page.locator("#run-results .fail").waitFor().then(() => {
      throw Error("The first RPC case failed before the concurrent edit.");
    })]);
    try {
      await page.locator("[data-edit-case]").nth(1).click();
      await page.fill("#case-source", "missing");
      await page.selectOption("#expected-kind", "type");
      await page.click("#add-case");
      await message("Case updated.");
    } finally { release(); }
    await message("Finished: 2/2 passed");
    assert.deepEqual(await page.locator("#run-results .pass").allInnerTexts(), results);
    await page.unroute("**/rpc");
    await page.click("[data-collection]");
    await message("Collection reloaded");
    await page.click("#run-collection");
    await message("Finished: 2/2 passed");
    assert.match(await page.locator("#run-results .pass").nth(1).innerText(), /expected type error[\s\S]*missing/);
    await page.locator("[data-delete-case]").nth(1).click();
    await message("Case deleted.");
    assert.equal(await page.locator("[data-edit-case]").count(), 1);
    console.log("PASS in-flight snapshots, collection reload, type error and case deletion");

    await other.reload();
    await other.click("[data-program]");
    await other.locator("#message").filter({hasText: "Program loaded"}).waitFor();
    await other.fill("#program-source", "40 + 2");
    await other.click("#save-program");
    await other.locator("#message").filter({hasText: "Program saved"}).waitFor();
    await page.fill("#program-source", "41 + 1");
    await page.click("#save-program");
    await message("changed on the server");
    assert.equal(await page.inputValue("#program-source"), "41 + 1");
    page.once("dialog", dialog => dialog.accept());
    await page.getByText("Reload server copy").click();
    await message("Program loaded");
    assert.equal(await page.inputValue("#program-source"), "40 + 2");
    await page.click("#toggle-password");
    await page.fill("#current-password", password);
    await page.fill("#new-password", randomBytes(24).toString("base64url"));
    await page.click("#change-password");
    await message("Password changed");
    await page.fill("#program-source", "42");
    await page.click("#save-program");
    await message("Program saved.");
    await page.click("#logout");
    await message("Signed out.");
    assert.equal(await page.locator(".layout").isVisible(), false);
    await page.fill("#auth-username", "second-" + randomBytes(5).toString("hex"));
    await page.fill("#auth-password", randomBytes(24).toString("base64url"));
    await page.click("#register");
    await message("Registration request accepted");
    page.once("dialog", dialog => dialog.accept());
    await page.click("#signin");
    await message("Signed in.");
    await page.getByText("No programs saved yet.").waitFor();
    assert.equal(await page.inputValue("#program-source"), "");
    assert.equal(await page.inputValue("#collection-name"), "");
    assert.equal(await page.locator("#run-results .pass").count(), 0);
    console.log("PASS stale save and reload, password rotation, logout and account switch");
  } finally {
    await browser.close();
  }
}
demonstrate().catch(error => { console.error(error.message); process.exitCode = 1; });
