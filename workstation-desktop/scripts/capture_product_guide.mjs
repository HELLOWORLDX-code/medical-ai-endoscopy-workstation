import { mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const output = join(root, "acceptance", "screenshots");
const target = process.argv[2] || "http://127.0.0.1:1421/";
await mkdir(output, { recursive: true });

const browser = await chromium.launch({ headless: true });
try {
  for (const [width, height] of [[1366, 768], [1920, 1080], [2560, 1440]]) {
    const page = await browser.newPage({ viewport: { width, height } });
    await page.goto(target, { waitUntil: "domcontentloaded" });
    await page.getByRole("button", { name: /功能介绍/ }).waitFor();
    await page.getByRole("button", { name: /功能介绍/ }).click();
    await page.getByRole("dialog", { name: "功能介绍与标准流程" }).waitFor();
    const path = join(output, `product-guide-${width}x${height}.png`);
    await page.screenshot({ path });
    console.log(`CAPTURED ${width}x${height} ${path}`);
    await page.close();
  }
} finally {
  await browser.close();
}
