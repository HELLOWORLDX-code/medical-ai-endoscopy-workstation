import { chromium } from "playwright";

const browser = await chromium.connectOverCDP("http://127.0.0.1:9223");
try {
  const page = browser.contexts()[0]?.pages()[0];
  if (!page) throw new Error("The workstation page is not available.");
  await page.waitForTimeout(2_000);

  const bodyText = await page.locator("body").innerText();
  const images = await page.locator("main img, img").evaluateAll((items) =>
    items.map((item) => ({
      alt: item.getAttribute("alt") || "",
      width: item.naturalWidth,
      height: item.naturalHeight,
      visible: Boolean(item.offsetWidth && item.offsetHeight),
    })),
  );
  const annotationButton = page.getByRole("button", { name: "AI 标注" });
  const canShowAnnotation =
    await annotationButton.isEnabled().catch(() => false);
  if (canShowAnnotation) {
    await annotationButton.click();
    await page.waitForTimeout(500);
  }
  await page.screenshot({
    path: "acceptance/latest-report-associated-image-20260728.png",
    fullPage: true,
  });

  const threeDButton = page.getByRole("button", { name: /三维查看|空间地图|内腔示意/ }).first();
  const canOpen3d = await threeDButton.isEnabled().catch(() => false);
  if (canOpen3d) {
    await threeDButton.click();
    await page.waitForTimeout(2_500);
    await page.screenshot({
      path: "acceptance/latest-report-3d-20260728.png",
      fullPage: true,
    });
  }

  console.log(JSON.stringify({
    hasDisplayError: /影像无法显示|无法安全恢复|重新导入视频并建立新病例/.test(bodyText),
    canShowAnnotation,
    canOpen3d,
    visibleImages: images.filter((item) => item.visible && item.width > 0),
    bodyHighlights: bodyText
      .split(/\r?\n/)
      .filter((line) => /资料已导入|AI 标注|三维查看|空间地图|OCR|病例/.test(line))
      .slice(0, 30),
  }, null, 2));
} finally {
  await browser.close();
}
