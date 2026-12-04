#!/usr/bin/env node

import { mkdir, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const skillRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const requireFromWorkstation = createRequire(path.join(skillRoot, "workstation-desktop", "package.json"));
const { chromium } = requireFromWorkstation("playwright");

const viewports = [
  { name: "1366x768", width: 1366, height: 768 },
  { name: "1920x1080", width: 1920, height: 1080 },
  { name: "2560x1440", width: 2560, height: 1440 },
];

function argument(name, fallback) {
  const index = process.argv.indexOf(`--${name}`);
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

const url = argument("url", "http://127.0.0.1:1420");
const runtimeUrl = argument("runtime-url", "");
const outputDirectory = path.resolve(argument("out", "assets/reference-screenshots"));
const browserChannel = argument("channel", process.platform === "win32" ? "msedge" : "");
const deviceScaleFactor = Number(argument("scale", "1"));
const logicalScaleFactor = Number(argument("logical-scale", "1"));
if (!Number.isFinite(deviceScaleFactor) || deviceScaleFactor < 1 || deviceScaleFactor > 2.5) {
  throw new Error("--scale must be a number between 1 and 2.5");
}
if (!Number.isFinite(logicalScaleFactor) || logicalScaleFactor < 1 || logicalScaleFactor > 2.5) {
  throw new Error("--logical-scale must be a number between 1 and 2.5");
}
await mkdir(outputDirectory, { recursive: true });

const browser = await chromium.launch({
  headless: true,
  ...(browserChannel ? { channel: browserChannel } : {}),
  ...(process.platform === "win32" && browserChannel ? { args: ["--headless=new"] } : {}),
});
let failed = false;
const logicalViewport = (viewport) => ({
  width: Math.max(1, Math.floor(viewport.width / logicalScaleFactor)),
  height: Math.max(1, Math.floor(viewport.height / logicalScaleFactor)),
});
const context = await browser.newContext({ viewport: logicalViewport(viewports[0]), deviceScaleFactor });
const page = await context.newPage();
try {
  for (const [viewportIndex, viewport] of viewports.entries()) {
    await page.setViewportSize(logicalViewport(viewport));
    // The workstation intentionally polls its local backend, so networkidle is
    // not a valid readiness signal. Wait for the real shell and one render beat.
    if (viewportIndex === 0) await page.goto(url, { waitUntil: "commit", timeout: 30_000 });
    await page.locator('[data-workstation-region="viewer"]').waitFor({ state: "visible", timeout: 15_000 });
    const expandAnalysis = page.getByTitle("展开分析面板");
    if (await expandAnalysis.isVisible().catch(() => false)) {
      await expandAnalysis.click();
      await page.locator("#analysis-tabpanel").waitFor({ state: "visible" });
    }
    const aiTab = page.getByRole("tab", { name: "AI 发现" });
    if (await aiTab.isVisible().catch(() => false)) await aiTab.click();
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}.png`), fullPage: false });
    const audit = await page.evaluate(() => {
      const isVisibleControl = (element) => {
        const style = window.getComputedStyle(element);
        if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse" || Number(style.opacity) === 0) return false;
        if (element.closest("[hidden], [aria-hidden=\"true\"]")) return false;
        if (element.getClientRects().length === 0) return false;
        const box = element.getBoundingClientRect();
        for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
          const parentStyle = window.getComputedStyle(parent);
          const scrollsChildren = [parentStyle.overflow, parentStyle.overflowX, parentStyle.overflowY].some((value) => ["scroll", "auto"].includes(value));
          if (!scrollsChildren) continue;
          const parentBox = parent.getBoundingClientRect();
          if (box.left < parentBox.left - 1 || box.top < parentBox.top - 1 || box.right > parentBox.right + 1 || box.bottom > parentBox.bottom + 1) return false;
        }
        return true;
      };
      const isClippedByAncestor = (element, box) => {
        for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
          const style = window.getComputedStyle(parent);
          // Scroll containers intentionally reveal only part of long lists. Hidden or
          // clipped ancestors, however, usually indicate a real responsive-layout bug.
          const clipsChildren = [style.overflow, style.overflowX, style.overflowY].some((value) => ["hidden", "clip"].includes(value));
          if (!clipsChildren) continue;
          const parentBox = parent.getBoundingClientRect();
          if (box.left < parentBox.left - 1 || box.top < parentBox.top - 1 || box.right > parentBox.right + 1 || box.bottom > parentBox.bottom + 1) return true;
        }
        return false;
      };
      const hasReachableBox = (element) => {
        if (!element) return false;
        const style = window.getComputedStyle(element);
        if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse" || element.closest("[hidden], [aria-hidden=\"true\"]")) return false;
        const box = element.getBoundingClientRect();
        return box.width >= 24 && box.height >= 16 && box.left >= -1 && box.top >= -1 && box.right <= window.innerWidth + 1 && box.bottom <= window.innerHeight + 1 && !isClippedByAncestor(element, box);
      };
      const root = document.documentElement;
      const viewer = document.querySelector('[data-workstation-region="viewer"]');
      const timelineSeek = document.querySelector(".timeline-seek");
      const firstKeyframe = document.querySelector(".timeline-keyframes .keyframe, .workstation-timeline .keyframe");
      const toast = document.querySelector(".workstation-toast");
      const toastBox = toast?.getBoundingClientRect();
      const viewerBox = viewer?.getBoundingClientRect();
      const textSources = [document.title, document.body.innerText || ""];
      const controls = [...document.querySelectorAll("button, input, select, textarea, [role=\"button\"], [role=\"tab\"]")];
      for (const element of controls) {
        for (const attribute of ["title", "placeholder", "aria-label", "value"]) {
          const value = attribute === "value" && "value" in element ? element.value : element.getAttribute(attribute);
          if (value) textSources.push(value);
        }
      }
      const visibleControls = controls.filter(isVisibleControl);
      const clippedControls = visibleControls.filter((element) => {
        const box = element.getBoundingClientRect();
        return box.width < 24 || box.height < 24 || box.left < -1 || box.top < -1 || box.right > window.innerWidth + 1 || box.bottom > window.innerHeight + 1 || isClippedByAncestor(element, box);
      });
      return {
        devicePixelRatio: window.devicePixelRatio,
        horizontalOverflow: root.scrollWidth > root.clientWidth + 1,
        hasOfflineLogAction: (document.body.innerText || "").includes("打开日志"),
        compactAnalysisActionVisible: Boolean([...document.querySelectorAll("button")].find((button) => button.getAttribute("aria-label") === "打开分析与复核面板" && isVisibleControl(button))),
        viewerPresent: Boolean(viewer),
        viewerAreaRatio: viewer ? (viewer.getBoundingClientRect().width * viewer.getBoundingClientRect().height) / (innerWidth * innerHeight) : 0,
        timelineSeekReachable: hasReachableBox(timelineSeek),
        keyframeReachable: hasReachableBox(firstKeyframe),
        toastBlocksViewer: Boolean(toastBox && viewerBox && toastBox.left < viewerBox.right && toastBox.right > viewerBox.left && toastBox.top < viewerBox.bottom && toastBox.bottom > viewerBox.top),
        clippedControlCount: clippedControls.length,
        clippedControls: clippedControls.slice(0, 12).map((element) => {
          const box = element.getBoundingClientRect();
          return {
            label: (element.getAttribute("aria-label") || element.getAttribute("title") || element.textContent || element.tagName).trim().replace(/\s+/g, " ").slice(0, 80),
            width: Math.round(box.width),
            height: Math.round(box.height),
            left: Math.round(box.left),
            top: Math.round(box.top),
          };
        }),
        replacementCharacterCount: (textSources.join("\n").match(/\uFFFD/g) || []).length,
        hasResultSummary: (document.body.innerText || "").includes("AI 辅助结果摘要") && (document.body.innerText || "").includes("建议复核方向"),
      };
    });
    const problems = [];
    if (Math.abs(audit.devicePixelRatio - deviceScaleFactor) > 0.01) problems.push(`devicePixelRatio is ${audit.devicePixelRatio}, expected ${deviceScaleFactor}`);
    if (!audit.hasOfflineLogAction && !audit.compactAnalysisActionVisible) problems.push("offline service state does not expose a log-directory action");
    if (audit.horizontalOverflow) problems.push("page has horizontal overflow");
    if (!audit.viewerPresent) problems.push('missing data-workstation-region="viewer"');
    if (audit.viewerAreaRatio < 0.28) problems.push(`viewer area ratio is only ${audit.viewerAreaRatio.toFixed(3)}`);
    if (logicalScaleFactor >= 1.5 && !audit.timelineSeekReachable) problems.push("time positioning track is not reachable at high Windows scaling");
    if (logicalScaleFactor >= 1.5 && !audit.keyframeReachable) problems.push("keyframe review strip is not reachable at high Windows scaling");
    if (audit.toastBlocksViewer) problems.push("visible toast overlaps the central medical viewer");
    if (audit.clippedControlCount > 0) problems.push(`${audit.clippedControlCount} controls are clipped or below 24px: ${JSON.stringify(audit.clippedControls)}`);
    if (audit.replacementCharacterCount > 0) problems.push(`${audit.replacementCharacterCount} replacement characters are visible in page text`);
    if (!audit.hasResultSummary && !audit.compactAnalysisActionVisible) problems.push("analysis panel does not expose a direct result summary and review direction");
    if (problems.length) {
      failed = true;
      console.error(`[${viewport.name}] ${problems.join("; ")}`);
    } else {
      console.log(`[${viewport.name} @ DPR ${deviceScaleFactor}x / Windows logical ${logicalScaleFactor}x] layout audit passed`);
    }
    const spatialEntry = page.locator('button[title*="内腔三维示意"]').first();
    const spatialEntryAudit = {
      visible: await spatialEntry.isVisible().catch(() => false),
      title: await spatialEntry.getAttribute("title").catch(() => ""),
    };
    if (!spatialEntryAudit.visible || !spatialEntryAudit.title?.includes("内腔三维示意") || await spatialEntry.isDisabled()) {
      failed = true;
      console.error(`[${viewport.name} spatial entry] single-image and video spatial entry is not discoverable`);
    } else {
      await spatialEntry.click();
      const spatialDialog = page.getByRole("dialog", { name: "单图 AI 内腔三维示意" });
      await spatialDialog.waitFor({ state: "visible", timeout: 15_000 });
      const lumenCanvas = spatialDialog.locator("canvas");
      await lumenCanvas.waitFor({ state: "visible", timeout: 15_000 });
      const canvasAudit = await lumenCanvas.evaluate((canvas) => ({
        width: canvas.width,
        height: canvas.height,
        hasWebGl: Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl")),
      }));
      if (canvasAudit.width < 100 || canvasAudit.height < 100 || !canvasAudit.hasWebGl) {
        failed = true;
        console.error(`[${viewport.name} spatial viewer] WebGL lumen canvas is unavailable or blank-sized`);
      }
      const canvasBeforeRotation = await lumenCanvas.screenshot();
      const canvasBox = await lumenCanvas.boundingBox();
      if (canvasBox) {
        await page.mouse.move(canvasBox.x + canvasBox.width * 0.45, canvasBox.y + canvasBox.height * 0.5);
        await page.mouse.down();
        await page.mouse.move(canvasBox.x + canvasBox.width * 0.62, canvasBox.y + canvasBox.height * 0.43, { steps: 8 });
        await page.mouse.up();
      }
      await page.waitForTimeout(200);
      const canvasAfterRotation = await lumenCanvas.screenshot();
      if (canvasBeforeRotation.equals(canvasAfterRotation)) {
        failed = true;
        console.error(`[${viewport.name} spatial viewer] drag gesture did not change the rendered lumen view`);
      }
      await spatialDialog.getByRole("button", { name: "原图定位" }).click();
      await spatialDialog.getByRole("img", { name: "当前内镜原图" }).waitFor({ state: "visible" });
      await spatialDialog.getByRole("button", { name: "内腔示意" }).click();
      await lumenCanvas.waitFor({ state: "visible" });
      await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}-spatial.png`), fullPage: false });
      await spatialDialog.getByRole("button", { name: "关闭单图内腔三维示意" }).click();
      await spatialDialog.waitFor({ state: "hidden" });
      console.log(`[${viewport.name} spatial viewer] open, rotate, source-image switch, and close workflow passed`);
    }

    const compactAnalysisAction = page.getByRole("button", { name: "打开分析与复核面板" });
    const compactDrawerNeeded = await compactAnalysisAction.isVisible().catch(() => false);
    if (compactDrawerNeeded) {
      await compactAnalysisAction.click();
      const compactPanel = page.locator("#analysis-tabpanel");
      await compactPanel.waitFor({ state: "visible" });
      await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}-analysis-drawer.png`), fullPage: false });
      const compactAudit = await compactPanel.evaluate((panel) => {
        const text = panel.textContent || "";
        const box = panel.getBoundingClientRect();
        return {
          insideViewport: box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight,
          hasLogAction: text.includes("打开日志"),
          hasResultSummary: text.includes("AI 辅助结果摘要") && text.includes("建议复核方向"),
        };
      });
      const compactProblems = [];
      if (!compactAudit.insideViewport) compactProblems.push("compact analysis drawer exceeds the viewport");
      if (!compactAudit.hasLogAction || !compactAudit.hasResultSummary) compactProblems.push("compact analysis drawer omits result summary or log action");
      if (compactProblems.length) {
        failed = true;
        console.error(`[${viewport.name} compact drawer] ${compactProblems.join("; ")}`);
      } else {
        console.log(`[${viewport.name} compact drawer] analysis and review drawer audit passed`);
      }
    }

    await page.getByRole("tab", { name: "报告草稿" }).click();
    await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}-report.png`), fullPage: false });
    const reportAudit = await page.evaluate(() => {
      const panel = document.querySelector("#analysis-tabpanel");
      const text = panel?.textContent || "";
      const fields = panel ? [...panel.querySelectorAll("input, textarea, select")] : [];
      return {
        panelPresent: Boolean(panel),
        horizontalOverflow: Boolean(panel && panel.scrollWidth > panel.clientWidth + 1),
        editableFieldCount: fields.filter((field) => !field.disabled).length,
        hasConclusion: text.includes("医生复核结论"),
        hasEvidence: text.includes("复核依据与随访建议"),
        hasSave: text.includes("保存草稿"),
        hasSign: text.includes("本地确认"),
        replacementCharacterCount: (text.match(/\uFFFD/g) || []).length,
      };
    });
    const reportProblems = [];
    if (!reportAudit.panelPresent) reportProblems.push("report panel is missing");
    if (reportAudit.horizontalOverflow) reportProblems.push("report panel has horizontal overflow");
    if (reportAudit.editableFieldCount < 4) reportProblems.push(`report editor exposes only ${reportAudit.editableFieldCount} editable fields`);
    if (!reportAudit.hasConclusion || !reportAudit.hasEvidence) reportProblems.push("report clinical text fields are missing");
    if (!reportAudit.hasSave || !reportAudit.hasSign) reportProblems.push("report save or local-confirm action is missing");
    if (reportAudit.replacementCharacterCount > 0) reportProblems.push("report panel contains replacement characters");
    if (reportProblems.length) {
      failed = true;
      console.error(`[${viewport.name} report] ${reportProblems.join("; ")}`);
    } else {
      console.log(`[${viewport.name} report] report editor audit passed`);
    }

    const conclusionField = page.getByLabel("医生复核结论");
    const originalConclusion = await conclusionField.inputValue();
    const focusProbe = `焦点保持回归-${viewport.name}`;
    await conclusionField.fill(focusProbe);
    await conclusionField.focus();
    await page.waitForTimeout(3_500);
    const focusAudit = await conclusionField.evaluate((field, expected) => ({
      valuePreserved: field.value === expected,
      focusPreserved: document.activeElement === field,
    }), focusProbe);
    if (!focusAudit.valuePreserved || !focusAudit.focusPreserved) {
      failed = true;
      console.error(`[${viewport.name} input focus] value or focus was lost during backend polling`);
    } else {
      console.log(`[${viewport.name} input focus] controlled input remained stable during backend polling`);
    }
    await conclusionField.fill(originalConclusion);
    await conclusionField.blur();
    await page.getByRole("tab", { name: "医生复核" }).click();
    const aiDraftAction = page.getByRole("button", { name: /AI 自动整理病例建议|配置 API 后生成智能草稿/ });
    if (!await aiDraftAction.isVisible().catch(() => false)) {
      failed = true;
      console.error(`[${viewport.name} AI draft] AI-assisted draft action is not visible in doctor review`);
    }
    await page.getByRole("tab", { name: "报告草稿" }).click();

    await page.getByRole("button", { name: "功能介绍" }).click();
    const guide = page.getByRole("dialog", { name: "功能介绍与标准流程" });
    await guide.waitFor({ state: "visible" });
    await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}-guide.png`), fullPage: false });
    const guideAudit = await guide.evaluate((dialog) => {
      const box = dialog.getBoundingClientRect();
      const text = dialog.textContent || "";
      return {
        insideViewport: box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight,
        horizontalOverflow: dialog.scrollWidth > dialog.clientWidth + 1,
        workflowComplete: ["1. 导入资料", "2. 本地分析", "3. 医生复核与报告"].every((label) => text.includes(label)),
        hasCloudBoundary: (text.includes("不发送图片、PDF 或 OCR 原文") || (text.includes("原图、PDF、OCR 原文") && text.includes("不会发送"))) && text.includes("不负责确诊、开药、剂量或手术决定"),
        hasNotice: text.includes("AI结果仅供医生复核参考，不作为独立诊断结论。"),
        sourceCount: dialog.querySelectorAll("[data-curated-source]").length,
      };
    });
    const guideProblems = [];
    if (!guideAudit.insideViewport) guideProblems.push("guide dialog exceeds the viewport");
    if (guideAudit.horizontalOverflow) guideProblems.push("guide dialog has horizontal overflow");
    if (!guideAudit.workflowComplete) guideProblems.push("guide workflow is incomplete");
    if (!guideAudit.hasCloudBoundary) guideProblems.push("guide omits the cloud-data or medical boundary");
    if (!guideAudit.hasNotice) guideProblems.push("guide omits the mandatory medical notice");
    if (guideAudit.sourceCount < 5) guideProblems.push(`guide exposes only ${guideAudit.sourceCount} curated sources`);
    if (guideProblems.length) {
      failed = true;
      console.error(`[${viewport.name} guide] ${guideProblems.join("; ")}`);
    } else {
      console.log(`[${viewport.name} guide] onboarding and source audit passed`);
    }

    await guide.getByRole("button", { name: "配置云端智能服务" }).click();
    const settings = page.getByRole("dialog", { name: "工作站设置" });
    await settings.waitFor({ state: "visible" });
    await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}-settings.png`), fullPage: false });
    const settingsAudit = await settings.evaluate((dialog) => {
      const box = dialog.getBoundingClientRect();
      const text = dialog.textContent || "";
      const apiKey = dialog.querySelector('input[type="password"]');
      const selects = [...dialog.querySelectorAll("select")];
      const provider = selects.find((select) => ["deepseek", "qwen", "zhipu", "openai-compatible"].every((value) => [...select.options].some((option) => option.value === value)));
      const model = selects.find((select) => [...select.options].some((option) => option.value === "deepseek-v4-flash"));
      const testButton = [...dialog.querySelectorAll("button")].find((button) => button.textContent?.includes("测试连接"));
      const saveCredentialButton = [...dialog.querySelectorAll("button")].find((button) => button.textContent?.includes("安全保存"));
      const deleteCredentialButton = [...dialog.querySelectorAll("button")].find((button) => button.textContent?.includes("删除已保存密钥"));
      return {
        insideViewport: box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight,
        horizontalOverflow: dialog.scrollWidth > dialog.clientWidth + 1,
        hasApiKey: Boolean(apiKey),
        hasProvider: Boolean(provider && provider.querySelectorAll("option").length >= 4),
        hasModel: Boolean(model && model.querySelectorAll("option").length >= 2),
        emptyKeyDisablesTest: Boolean(testButton?.disabled),
        hasLocalOnlyStatement: text.includes("默认只保存在本次运行内存中") && text.includes("不会自动发送到云端"),
        hasCredentialProtection: text.includes("Windows") && text.includes("凭据管理器") && Boolean(saveCredentialButton && deleteCredentialButton),
        hasSendReview: (text.includes("每次调用前都会展示完整外发文字") || text.includes("每次调用前都会展示完整外发证据")) && text.includes("未确认同次检查的 OCR"),
        hasNotice: text.includes("AI结果仅供医生复核参考，不作为独立诊断结论。"),
      };
    });
    const settingsProblems = [];
    if (!settingsAudit.insideViewport) settingsProblems.push("settings dialog exceeds the viewport");
    if (settingsAudit.horizontalOverflow) settingsProblems.push("settings dialog has horizontal overflow");
    if (!settingsAudit.hasApiKey || !settingsAudit.hasProvider || !settingsAudit.hasModel) settingsProblems.push("cloud AI provider, credentials, or model controls are missing");
    if (!settingsAudit.emptyKeyDisablesTest) settingsProblems.push("connection test is enabled with an empty API key");
    if (!settingsAudit.hasLocalOnlyStatement || !settingsAudit.hasCredentialProtection || !settingsAudit.hasSendReview) settingsProblems.push("settings omit local-memory, Windows credential, or outbound-text privacy controls");
    if (!settingsAudit.hasNotice) settingsProblems.push("settings omit the mandatory medical notice");
    if (settingsProblems.length) {
      failed = true;
      console.error(`[${viewport.name} settings] ${settingsProblems.join("; ")}`);
    } else {
      console.log(`[${viewport.name} settings] cloud AI discoverability and privacy audit passed`);
    }
    const providerSelect = settings.locator("select").first();
    await providerSelect.selectOption("openai-compatible");
    const customAudit = await settings.evaluate((dialog) => {
      const text = dialog.textContent || "";
      const endpoint = dialog.querySelector('input[type="url"]');
      const model = [...dialog.querySelectorAll('input[type="text"]')].find((input) => input.placeholder.includes("模型"));
      return {
        hasEndpoint: Boolean(endpoint),
        hasCustomModel: Boolean(model),
        hasEndpointBoundary: text.includes("/chat/completions") && text.includes("不接受 localhost、内网"),
      };
    });
    const customProblems = [];
    if (!customAudit.hasEndpoint || !customAudit.hasCustomModel) customProblems.push("custom provider fields are missing");
    if (!customAudit.hasEndpointBoundary) customProblems.push("custom provider endpoint boundary is missing");
    await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}-settings-custom.png`), fullPage: false });
    if (customProblems.length) {
      failed = true;
      console.error(`[${viewport.name} custom provider] ${customProblems.join("; ")}`);
    } else {
      console.log(`[${viewport.name} custom provider] advanced endpoint boundary audit passed`);
    }
    await providerSelect.selectOption("deepseek");
    await settings.getByRole("button", { name: "关闭设置" }).click();
    await page.getByRole("button", { name: "导入检查资料", exact: true }).click();
    const caseDialog = page.getByRole("dialog", { name: "建立本地病例" });
    await caseDialog.waitFor({ state: "visible" });
    const caseAudit = await caseDialog.evaluate((dialog) => {
      const box = dialog.getBoundingClientRect();
      const text = dialog.textContent || "";
      const fields = [...dialog.querySelectorAll("input")];
      const submit = [...dialog.querySelectorAll("button")].find((button) => button.textContent?.includes("建立病例"));
      return {
        insideViewport: box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight,
        fieldCount: fields.length,
        hasMinimumFields: ["检查编号", "患者标识", "检查类型"].every((label) => text.includes(label)),
        offlineSubmitDisabled: text.includes("本地服务未连接") ? Boolean(submit?.disabled) : true,
        identityBoundary: text.includes("不会从图片或文件名推测患者身份"),
      };
    });
    const caseProblems = [];
    if (!caseAudit.insideViewport) caseProblems.push("new-case dialog exceeds the viewport");
    if (caseAudit.fieldCount !== 3 || !caseAudit.hasMinimumFields) caseProblems.push("new-case dialog does not expose the three minimum fields");
    if (!caseAudit.offlineSubmitDisabled) caseProblems.push("new-case submit remains enabled while local service is unavailable");
    if (!caseAudit.identityBoundary) caseProblems.push("new-case dialog omits the patient-identity boundary");
    if (caseProblems.length) {
      failed = true;
      console.error(`[${viewport.name} new case] ${caseProblems.join("; ")}`);
    } else {
      console.log(`[${viewport.name} case-first import] local case entry and import guard audit passed`);
    }
    await page.screenshot({ path: path.join(outputDirectory, `${viewport.name}-case-first-import.png`), fullPage: false });
    await caseDialog.getByRole("button", { name: "取消", exact: true }).click();
    if (compactDrawerNeeded) await page.getByTitle("收起分析面板").click();
  }

  if (!runtimeUrl) {
    failed = true;
    console.error("[runtime workflow] --runtime-url is required for persisted case and AI workflow checks");
  } else {
    const runtimePage = await context.newPage();
    runtimePage.on("response", async (response) => {
      if (!response.url().includes("/external-ai/drafts")) return;
      const request = response.request();
      await writeFile(
        path.join(outputDirectory, "runtime-external-ai-response.json"),
        JSON.stringify({
          status: response.status(),
          request: request.postDataJSON(),
          response: await response.json().catch(() => null),
        }, null, 2),
        "utf8",
      ).catch(() => undefined);
    });
    try {
      await runtimePage.addInitScript(() => localStorage.setItem("medical-workstation-guide-v2", "shown"));
      await runtimePage.goto(runtimeUrl, { waitUntil: "commit", timeout: 30_000 });
      await runtimePage.locator('[data-workstation-region="viewer"]').waitFor({ state: "visible", timeout: 20_000 });
      const seededExam = runtimePage.getByText(/AUDIT-AI-[A-F0-9]+/).first();
      await seededExam.waitFor({ state: "visible", timeout: 30_000 });

      const newExamId = `AUDIT-CASE-${Date.now()}`;
      const newPatientId = `脱敏验收-${String(Date.now()).slice(-6)}`;
      await runtimePage.getByRole("button", { name: "新建病例", exact: true }).click();
      const caseDialog = runtimePage.getByRole("dialog", { name: "建立本地病例" });
      await caseDialog.waitFor({ state: "visible" });
      await caseDialog.getByLabel("检查编号").fill(newExamId);
      await caseDialog.getByLabel("患者标识").fill(newPatientId);
      await caseDialog.getByLabel("检查类型").fill("结肠镜检查");
      await caseDialog.getByRole("button", { name: "建立病例", exact: true }).click();
      await caseDialog.waitFor({ state: "hidden", timeout: 20_000 });
      await runtimePage.getByText(newExamId, { exact: true }).first().waitFor({ state: "visible", timeout: 20_000 });
      await runtimePage.reload({ waitUntil: "commit" });
      await runtimePage.locator('[data-workstation-region="viewer"]').waitFor({ state: "visible", timeout: 20_000 });
      await runtimePage.getByText(newExamId, { exact: true }).first().waitFor({ state: "visible", timeout: 20_000 });
      console.log("[runtime workflow] new case submitted through UI and remained after reload");

      const newCaseRow = runtimePage.getByTitle("打开病例").filter({ hasText: newExamId }).first();
      await newCaseRow.click();
      await runtimePage.locator(".workstation-exam-id").filter({ hasText: newExamId }).waitFor({ state: "visible", timeout: 20_000 });
      await runtimePage.getByRole("button", { name: "导入检查资料", exact: true }).click();
      const importCenter = runtimePage.getByRole("dialog", { name: "导入资料" });
      await importCenter.waitFor({ state: "visible" });
      const importAudit = await importCenter.evaluate((dialog, examId) => {
        const box = dialog.getBoundingClientRect();
        const text = dialog.textContent || "";
        return {
          insideViewport: box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight,
          horizontalOverflow: dialog.scrollWidth > dialog.clientWidth + 1,
          hasAllWorkflows: ["导入图片到当前病例", "导入报告到当前病例", "导入视频到当前病例", "批量分析图片"].every((label) => text.includes(label)),
          hasMultiImageGuidance: text.includes("一次选择多张图片") && text.includes(examId),
          hasLocalBoundary: text.includes("文件默认只在本机处理"),
          hasShortcut: text.includes("Ctrl+O"),
          hasNotice: text.includes("AI结果仅供医生复核参考，不作为独立诊断结论。"),
        };
      }, newExamId);
      const importProblems = [];
      if (!importAudit.insideViewport) importProblems.push("import center exceeds the viewport");
      if (importAudit.horizontalOverflow) importProblems.push("import center has horizontal overflow");
      if (!importAudit.hasAllWorkflows) importProblems.push("import center omits a supported workflow");
      if (!importAudit.hasMultiImageGuidance) importProblems.push("import center does not bind multiple images to the selected case");
      if (!importAudit.hasLocalBoundary || !importAudit.hasShortcut || !importAudit.hasNotice) importProblems.push("import center omits local-processing, shortcut, or medical-boundary guidance");
      if (importProblems.length) throw new Error(`[runtime import center] ${importProblems.join("; ")}`);

      await importCenter.locator("summary").click();
      await importCenter.getByRole("button", { name: /批量分析图片/ }).click();
      const batchDialog = runtimePage.getByRole("dialog", { name: "批量内镜图像分析" });
      await batchDialog.waitFor({ state: "visible" });
      const batchAudit = await batchDialog.evaluate((dialog) => {
        const text = dialog.textContent || "";
        const startButton = [...dialog.querySelectorAll("button")].find((button) => button.textContent?.includes("开始批量分析"));
        return {
          emptyBatchDisablesStart: Boolean(startButton?.disabled),
          hasBoundedSelection: text.includes("最多 200 张"),
          hasSequentialModelStatement: text.includes("串行调用现有三模型"),
          hasNotice: text.includes("AI结果仅供医生复核参考，不作为独立诊断结论。"),
        };
      });
      if (!batchAudit.emptyBatchDisablesStart || !batchAudit.hasBoundedSelection || !batchAudit.hasSequentialModelStatement || !batchAudit.hasNotice) {
        throw new Error("[runtime batch analysis] batch safety or medical-boundary contract is incomplete");
      }
      await runtimePage.screenshot({ path: path.join(outputDirectory, "runtime-case-multi-image-import.png"), fullPage: false });
      await batchDialog.getByRole("button", { name: "关闭", exact: true }).click();
      console.log("[runtime workflow] selected-case multi-image import and batch analysis entry passed");

      await runtimePage.getByText(/AUDIT-AI-[A-F0-9]+/).first().click();
      await runtimePage.getByText(/AUDIT-AI-[A-F0-9]+/).first().waitFor({ state: "visible", timeout: 20_000 });
      await runtimePage.getByRole("button", { name: /智能服务/ }).click();
      const settingsDialog = runtimePage.getByRole("dialog", { name: "工作站设置" });
      await settingsDialog.waitFor({ state: "visible" });
      await settingsDialog.locator('input[type="password"]').fill("audit-only-never-sent");
      await settingsDialog.getByRole("button", { name: "测试连接" }).click();
      await settingsDialog.getByText(/已连接；/).waitFor({ state: "visible", timeout: 10_000 });
      await settingsDialog.getByRole("button", { name: "关闭设置" }).click();

      await runtimePage.getByRole("tab", { name: "医生复核" }).click();
      const conclusion = runtimePage.getByLabel("复核结论");
      const beforeDraft = await conclusion.inputValue();
      const aiAction = runtimePage.getByRole("button", { name: "AI 自动整理病例建议" });
      await aiAction.click();
      await runtimePage.getByRole("status").filter({ hasText: /正在整理脱敏病例证据|AI 正在整理/ }).first().waitFor({ state: "visible", timeout: 5_000 }).catch(() => undefined);
      await runtimePage.waitForFunction(
        ({ selector, previous }) => {
          const field = document.querySelector(selector);
          return field instanceof HTMLTextAreaElement && field.value !== previous && field.value.includes("云端 AI");
        },
        { selector: 'textarea[placeholder*="AI 分析完成后"]', previous: beforeDraft },
        { timeout: 15_000 },
      );
      await runtimePage.screenshot({ path: path.join(outputDirectory, "runtime-case-ai-workflow.png"), fullPage: false });
      console.log("[runtime workflow] isolated cloud transport produced and adopted a case-specific AI draft");
    } catch (error) {
      failed = true;
      await runtimePage.screenshot({
        path: path.join(outputDirectory, "runtime-workflow-failure.png"),
        fullPage: false,
      }).catch(() => undefined);
      await writeFile(
        path.join(outputDirectory, "runtime-workflow-failure.txt"),
        await runtimePage.locator("body").innerText().catch(() => "页面文字无法读取"),
        "utf8",
      ).catch(() => undefined);
      console.error(`[runtime workflow] ${error instanceof Error ? error.message : String(error)}`);
    } finally {
      await runtimePage.close();
    }
  }
} finally {
  await page.close();
  await context.close();
  await browser.close();
}

if (failed) process.exitCode = 1;
