import { chromium } from "playwright";

const [, , mode, waitSeconds = "180"] = process.argv;
const actionIndex = { image: 0, report: 1, video: 2 }[mode];
if (actionIndex === undefined && mode !== "assistant-report") {
  throw new Error(`Unsupported import mode: ${mode ?? "missing"}`);
}

const browser = await chromium.connectOverCDP("http://127.0.0.1:9223");
try {
  const page = browser.contexts()[0]?.pages()[0];
  if (!page) throw new Error("The workstation page is not available.");

  if (mode === "assistant-report") {
    const attachButton = page.locator('button[title="读取本地资料"]');
    if (!await attachButton.isVisible().catch(() => false)) {
      const assistantButton = page.getByRole("button", { name: "AI 助手" });
      await assistantButton.click();
    }
    await attachButton.waitFor({ state: "visible" });
    await attachButton.click();
    await page.waitForTimeout(Number(waitSeconds) * 1000);
  } else {
    const dialog = page.locator(
      'section[role="dialog"][aria-labelledby="import-center-title"]',
    );
    if (!await dialog.isVisible().catch(() => false)) {
      await page.locator("button.border-action.bg-action.h-9.w-full").first().click();
      await page.waitForTimeout(250);
      const blockingDialog = page.locator(
        'section[role="dialog"]:not([aria-labelledby="import-center-title"]):visible',
      ).last();
      if (await blockingDialog.isVisible().catch(() => false)) {
        await blockingDialog.locator("button:visible").last().click();
      }
      await dialog.waitFor({ state: "visible" });
    }

    const primaryActions = dialog.locator("div.grid.gap-3.p-5 > button");
    const mediaButton = primaryActions.nth(actionIndex);
    await mediaButton.waitFor({ state: "visible" });
    await mediaButton.click();
    await page.waitForTimeout(Number(waitSeconds) * 1000);
  }
} finally {
  await browser.close();
}
