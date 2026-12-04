import { chromium } from "playwright";

const browser = await chromium.connectOverCDP("http://127.0.0.1:9223");
try {
  const page = browser.contexts()[0]?.pages()[0];
  if (!page) throw new Error("The workstation page is not available.");
  const closeButton = page.locator('button[title="关闭智能助手"]');
  if (await closeButton.isVisible().catch(() => false)) {
    await closeButton.click();
  }
} finally {
  await browser.close();
}
