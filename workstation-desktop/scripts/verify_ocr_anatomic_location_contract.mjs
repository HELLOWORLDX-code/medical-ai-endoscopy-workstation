import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const sourceUrl = new URL("../src/lib/anatomic-location.ts", import.meta.url);
const source = await readFile(sourceUrl, "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const module = { exports: {} };
new Function("exports", "module", compiled)(module.exports, module);

const { buildAnatomicLocationHints } = module.exports;
const hints = buildAnatomicLocationHints([
  { scene: "polyp", entity: "息肉", polarity: "positive", location: "胃窦", evidence: { text: "胃窦可见息肉" } },
  { scene: "tumor_like", entity: "占位", polarity: "uncertain", location: "食管下段", evidence: { text: "食管下段待排占位" } },
  { scene: "polyp", entity: "息肉", polarity: "negative", location: "乙状结肠", evidence: { text: "乙状结肠未见息肉" } },
  { scene: "inflammation", entity: "炎症", polarity: "positive", location: "贲门", evidence: { text: "贲门黏膜充血" } },
  { scene: "other", entity: "异常", polarity: "positive", location: "未注明", evidence: { text: "部位未注明" } },
]);

assert.deepEqual(hints.map((hint) => hint.zoneId), ["stomach", "esophagus", "junction"]);
assert.equal(hints.some((hint) => hint.location === "乙状结肠"), false);
assert.equal(hints.some((hint) => hint.location === "未注明"), false);
console.log("OCR anatomic-location contract passed");
