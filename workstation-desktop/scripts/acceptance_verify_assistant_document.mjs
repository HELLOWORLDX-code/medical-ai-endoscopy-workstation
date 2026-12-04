import { chromium } from "playwright";

const browser = await chromium.connectOverCDP("http://127.0.0.1:9223");
try {
  const page = browser.contexts()[0]?.pages()[0];
  if (!page) throw new Error("The workstation page is not available.");

  const confirmation = page.getByRole("button", { name: "确认引用脱敏摘要" });
  await confirmation.waitFor({ state: "visible", timeout: 120_000 });
  const previewText = await page.locator("body").innerText();
  await page.screenshot({
    path: "acceptance/assistant-local-document-preview-20260728.png",
    fullPage: true,
  });
  await confirmation.click();

  const attachment = page.getByText("已引用本地资料：");
  const hasMarkedAttachment = await attachment
    .isVisible({ timeout: 5_000 })
    .catch(() => false);
  await page.screenshot({
    path: "acceptance/assistant-local-document-confirmed-20260728.png",
    fullPage: true,
  });

  console.log(JSON.stringify({
    confirmationVisible: true,
    containsPatientIdentity:
      /姓名|身份证|手机号|电话/.test(previewText),
    summaryLength: previewText.length,
    hasMarkedAttachment,
    preview: previewText.slice(0, 600),
  }, null, 2));
} finally {
  await browser.close();
}
