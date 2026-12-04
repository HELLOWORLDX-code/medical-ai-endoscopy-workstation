import fs from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

const baseUrl = process.argv[2] || "http://127.0.0.1:4174/?__workstation_audit=1";
const outputDir = path.resolve(import.meta.dirname, "..", "acceptance", "medical-assistant-contrast");
const viewports = [
  { width: 1366, height: 768 },
  { width: 1920, height: 1080 },
  { width: 2560, height: 1440 },
];

await fs.mkdir(outputDir, { recursive: true });
const browser = await chromium.launch({ headless: true });
const results = [];

try {
  for (const viewport of viewports) {
    const page = await browser.newPage({ viewport });
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    await page.addInitScript(() => window.localStorage.setItem("medical-workstation-guide-v2", "shown"));
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });

    await page.getByTitle("配置 DeepSeek 智能文字服务").click();
    await page.getByLabel("API Key").fill("ui-audit-placeholder-not-a-real-provider-key");
    await page.getByRole("button", { name: "测试连接" }).click();
    await page.getByRole("status").filter({ hasText: "已连接" }).waitFor();
    await page.getByTitle("关闭设置").click();
    await page.getByTitle("打开智能 AI 医学助手").click();
    await page.getByText("你好，我是智能 AI 医学助手。").waitFor();
    await page.waitForTimeout(250);

    const dialog = page.locator(".medical-assistant-dialog");
    const geometry = await dialog.evaluate((element) => {
      const rect = element.getBoundingClientRect();
      return {
        left: rect.left,
        top: rect.top,
        right: rect.right,
        bottom: rect.bottom,
        scrollWidth: element.scrollWidth,
        clientWidth: element.clientWidth,
      };
    });
    const colors = await dialog.evaluate((element) => {
      const style = getComputedStyle(element);
      const textarea = element.querySelector("textarea");
      return {
        muted: style.getPropertyValue("--muted").trim(),
        subtle: style.getPropertyValue("--subtle").trim(),
        placeholder: textarea ? getComputedStyle(textarea, "::placeholder").color : "",
      };
    });

    if (geometry.left < 0 || geometry.top < 0 || geometry.right > viewport.width || geometry.bottom > viewport.height) {
      throw new Error(`${viewport.width}x${viewport.height}: assistant dialog exceeds viewport`);
    }
    if (geometry.scrollWidth > geometry.clientWidth + 1) {
      throw new Error(`${viewport.width}x${viewport.height}: assistant dialog has horizontal overflow`);
    }
    if (pageErrors.length) {
      throw new Error(`${viewport.width}x${viewport.height}: ${pageErrors.join(" | ")}`);
    }

    const screenshot = path.join(outputDir, `assistant-contrast-${viewport.width}x${viewport.height}.png`);
    await page.screenshot({ path: screenshot, fullPage: false });
    results.push({ viewport, colors, geometry, screenshot });
    await page.close();
  }
} finally {
  await browser.close();
}

console.log(JSON.stringify(results, null, 2));
