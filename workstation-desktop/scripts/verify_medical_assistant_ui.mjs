import fs from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

const baseUrl = process.argv[2] || "http://127.0.0.1:4174/?__workstation_audit=1";
const outputDir = path.resolve(import.meta.dirname, "..", "acceptance", "medical-assistant-chat");
const viewports = [
  { width: 1366, height: 768 },
  { width: 1920, height: 1080 },
  { width: 2560, height: 1440 },
];

await fs.mkdir(outputDir, { recursive: true });
const browser = await chromium.launch({ headless: true });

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
    await page.waitForTimeout(500);
    const settingsText = await page.getByRole("dialog").innerText();
    if (!settingsText.includes("已连接")) {
      throw new Error(`${viewport.width}x${viewport.height}: connection audit did not become ready:\n${settingsText}`);
    }
    await page.getByTitle("关闭设置").click();

    await page.getByTitle("打开智能 AI 医学助手").click();
    await page.getByRole("heading", { name: "智能 AI 医学助手" }).waitFor();
    await page.getByText("正在准备医学问答界面").waitFor();
    await page.screenshot({
      path: path.join(outputDir, `medical-assistant-loading-${viewport.width}x${viewport.height}.png`),
      fullPage: false,
    });
    if (await page.getByText("你好，我是智能 AI 医学助手。").isVisible()) {
      throw new Error(`${viewport.width}x${viewport.height}: welcome message appeared before initialization completed`);
    }
    await page.getByText("你好，我是智能 AI 医学助手。").waitFor();
    const input = page.getByPlaceholder(/输入医学或工作站使用问题/);
    await input.fill("反流性食管炎的医生复核重点有哪些？");
    await input.press("Enter");
    await page.getByText(/AI (?:建议|医学回答)已生成完毕/).waitFor({ timeout: 15_000 });
    for (const title of ["当前证据", "可能的复核方向", "需要补充的信息", "建议采取的下一步", "不能确定的内容"]) {
      await page.getByRole("heading", { name: title }).waitFor();
    }
    const composerGeometry = await page.locator(".assistant-composer").evaluate((element) => {
      const rect = (target) => {
        if (!target) return null;
        const box = target.getBoundingClientRect();
        return { left: box.left, top: box.top, width: box.width, height: box.height };
      };
      return {
        composer: rect(element),
        documentButton: rect(element.querySelector(".assistant-document-button")),
        textarea: rect(element.querySelector("textarea")),
        sendButton: rect(element.querySelector('button[title="发送消息"]')),
      };
    });
    if (!composerGeometry.documentButton || !composerGeometry.textarea || !composerGeometry.sendButton) {
      throw new Error(`${viewport.width}x${viewport.height}: assistant composer controls are incomplete`);
    }
    const center = (rect) => rect.top + rect.height / 2;
    const centers = [
      center(composerGeometry.documentButton),
      center(composerGeometry.textarea),
      center(composerGeometry.sendButton),
    ];
    if (Math.max(...centers) - Math.min(...centers) > 2) {
      throw new Error(`${viewport.width}x${viewport.height}: assistant composer controls are not vertically aligned`);
    }
    const sectionHeadingSize = Number.parseFloat(await page.getByRole("heading", { name: "当前证据" }).evaluate((element) => getComputedStyle(element).fontSize));
    const sectionBodySize = Number.parseFloat(await page.getByRole("heading", { name: "当前证据" }).locator("xpath=following-sibling::ul").evaluate((element) => getComputedStyle(element).fontSize));
    if (sectionHeadingSize <= sectionBodySize) {
      throw new Error(`${viewport.width}x${viewport.height}: assistant response typography has no visible hierarchy`);
    }
    await page.waitForTimeout(100);
    const persistedSessions = await page.evaluate(() => JSON.parse(window.localStorage.getItem("medical-assistant-conversations-v1") || "[]"));
    if (!Array.isArray(persistedSessions) || !persistedSessions.length || persistedSessions[0].messages.length < 2) {
      throw new Error(`${viewport.width}x${viewport.height}: completed conversation was not persisted locally`);
    }
    await page.getByRole("button", { name: "历史", exact: true }).click();
    await page.getByRole("heading", { name: "本地会话历史" }).waitFor();
    await page.getByRole("button", { name: "关闭智能助手" }).count();
    await page.getByRole("dialog", { name: "本地会话历史" }).getByRole("button").first().click();

    const articleCountBeforeStop = await page.locator(".medical-assistant-dialog article").count();
    const storedMessageCountBeforeStop = persistedSessions[0].messages.length;
    await input.fill("请停止这次测试回复。");
    await input.press("Enter");
    await page.getByText(/正在整理已确认的脱敏证据|正在生成医生复核重点/).waitFor();
    await page.getByText("停止生成").click();
    await page.getByText("已停止本次生成，后续返回内容不会写入当前会话。").waitFor();
    await page.waitForTimeout(900);
    const articleCountAfterStop = await page.locator(".medical-assistant-dialog article").count();
    if (articleCountAfterStop !== articleCountBeforeStop + 1) {
      throw new Error(`${viewport.width}x${viewport.height}: cancelled provider response was written into the conversation`);
    }
    const sessionsAfterStop = await page.evaluate(() => JSON.parse(window.localStorage.getItem("medical-assistant-conversations-v1") || "[]"));
    if (sessionsAfterStop[0].messages.length !== storedMessageCountBeforeStop + 1 || sessionsAfterStop[0].messages.at(-1)?.role !== "user") {
      throw new Error(`${viewport.width}x${viewport.height}: cancelled provider response was persisted locally`);
    }

    const geometry = await page.locator(".medical-assistant-dialog").evaluate((element) => {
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
    if (geometry.left < 0 || geometry.top < 0 || geometry.right > viewport.width || geometry.bottom > viewport.height) {
      throw new Error(`${viewport.width}x${viewport.height}: chat dialog exceeds viewport`);
    }
    if (geometry.scrollWidth > geometry.clientWidth + 1) {
      throw new Error(`${viewport.width}x${viewport.height}: chat dialog has horizontal overflow`);
    }
    if (pageErrors.length) {
      throw new Error(`${viewport.width}x${viewport.height}: page errors: ${pageErrors.join(" | ")}`);
    }

    await page.screenshot({
      path: path.join(outputDir, `medical-assistant-${viewport.width}x${viewport.height}.png`),
      fullPage: false,
    });
    console.log(`[${viewport.width}x${viewport.height}] medical assistant chat audit passed`);
    await page.close();
  }
} finally {
  await browser.close();
}
