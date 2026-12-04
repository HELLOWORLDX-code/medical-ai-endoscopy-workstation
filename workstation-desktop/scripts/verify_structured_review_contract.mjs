import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const desktopRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const appPath = path.join(desktopRoot, "src", "App.tsx");
const apiPath = path.join(desktopRoot, "src", "lib", "local-api.ts");
const analysisPath = path.join(desktopRoot, "src", "components", "workstation", "analysis.tsx");
const appSource = fs.readFileSync(appPath, "utf8");
const apiSource = fs.readFileSync(apiPath, "utf8");
const analysisSource = fs.readFileSync(analysisPath, "utf8");
const appFile = ts.createSourceFile(appPath, appSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const failures = [];

const compact = (node) => node.getText(appFile).replace(/\s+/g, " ");
const fail = (message) => failures.push(message);

function walk(node, predicate, matches = []) {
  if (predicate(node)) matches.push(node);
  ts.forEachChild(node, (child) => {
    walk(child, predicate, matches);
  });
  return matches;
}

function variable(name) {
  return walk(appFile, (node) => ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.name.text === name)[0];
}

function functionBody(name) {
  const declaration = variable(name);
  let initializer = declaration?.initializer;
  if (initializer && ts.isCallExpression(initializer) && compact(initializer.expression) === "useCallback") initializer = initializer.arguments[0];
  if (!initializer || !(ts.isArrowFunction(initializer) || ts.isFunctionExpression(initializer)) || !ts.isBlock(initializer.body)) {
    fail(`Cannot find block-bodied function ${name}.`);
    return null;
  }
  return initializer.body;
}

function jsxElements(name) {
  return walk(appFile, (node) => (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && compact(node.tagName) === name);
}

function jsxAttribute(element, name) {
  return element.attributes.properties.find((property) => ts.isJsxAttribute(property) && compact(property.name) === name);
}

function dirtyCallback(element, attributeName, fieldName) {
  const attribute = jsxAttribute(element, attributeName);
  const expression = attribute?.initializer && ts.isJsxExpression(attribute.initializer) ? attribute.initializer.expression : null;
  return Boolean(expression && walk(expression, (node) => ts.isCallExpression(node)
    && compact(node.expression) === "markReviewDirty"
    && compact(node.arguments[0]) === `"${fieldName}"`).length);
}

for (const sourceField of [
  'export type DoctorResult = "not_documented" | "true_polyp" | "false_positive" | "no_abnormality" | "uncertain"',
  "doctor_result: DoctorResult",
  "recommendations: string[]",
  "disposition_advice: string",
  "structured_lesions: DoctorStructuredLesion[]",
  "morphology_description: string",
  "doctor_assessment: string",
]) {
  if (!apiSource.includes(sourceField)) fail(`local-api.ts is missing contract field: ${sourceField}.`);
}

const saveBody = functionBody("saveLocalReview");
if (saveBody) {
  const saveText = compact(saveBody);
  for (const mapping of [
    "doctor_result: localReviewForm.doctorResult",
    "recommendations: localReviewForm.recommendations",
    "disposition_advice: localReviewForm.dispositionAdvice",
    "structured_lesions: localReviewForm.structuredLesions",
  ]) {
    if (!saveText.includes(mapping)) fail(`Save request does not fully map ${mapping}.`);
  }
}

const reloadText = compact(variable("reviewToForm")?.initializer || appFile);
for (const mapping of [
  "doctorResult: review.doctor_result",
  "recommendations: [...(review.recommendations || [])]",
  "dispositionAdvice: review.disposition_advice",
  "structuredLesions: (review.structured_lesions || []).map",
]) {
  if (!reloadText.includes(mapping)) fail(`Case reload does not restore ${mapping}.`);
}
if (!appSource.includes("detail.review ? reviewToForm(detail.review) : restoredPrefill ? competitionPrefillReviewToForm(restoredPrefill) : emptyReviewForm()")) fail("Historical case load must restore the persisted structured review or its exact case-package prefill.");
if (!appSource.includes("effectiveBoundCase?.review") || !appSource.includes("reviewToForm(effectiveBoundCase.review)")) fail("Bound media reload must restore the structured review only from the identity-checked case.");
if (!appSource.includes("competitionPrefillReviewToForm(demoPrefill)")) fail("Reviewed competition media must restore its isolated structured review prefill without overwriting a saved doctor review.");

const localDoctorPanel = jsxElements("DoctorReviewPanel").find((element) => compact(element).includes("localReviewForm.doctorResult"));
const reportEditor = jsxElements("ReportEditor")[0];
for (const [element, label] of [[localDoctorPanel, "DoctorReviewPanel"], [reportEditor, "ReportEditor"]]) {
  if (!element) {
    fail(`Cannot find local ${label}.`);
    continue;
  }
  for (const [attribute, field] of [
    ["onDoctorResult", "doctorResult"],
    ["onRecommendations", "recommendations"],
    ["onDispositionAdvice", "dispositionAdvice"],
    ["onStructuredLesions", "structuredLesions"],
  ]) {
    if (!dirtyCallback(element, attribute, field)) fail(`${label} ${attribute} must use markReviewDirty for ${field}.`);
  }
}

const dirtyBody = functionBody("markReviewDirty");
if (dirtyBody) {
  const dirtyText = compact(dirtyBody);
  for (const invalidation of ["setGeneratedReport(null)", "setReviewSignOpen(false)", "stashed: false"]) {
    if (!dirtyText.includes(invalidation)) fail(`Structured edits must retain dirty invalidation: ${invalidation}.`);
  }
}

const completenessText = compact(variable("isStructuredReviewComplete")?.initializer || appFile);
for (const gate of [
  'review.doctorResult === "not_documented"',
  'review.doctorResult === "false_positive"',
  'review.doctorResult === "no_abnormality"',
  "review.recommendations.some((item) => item.trim())",
  "review.dispositionAdvice.trim()",
  "review.structuredLesions.length > 0",
  "lesion.doctor_assessment.trim()",
  "lesion.count === null",
  "Number.isInteger(lesion.count)",
  "Number(lesion.count) >= 1",
  "Number(lesion.count) <= 100",
]) {
  if (!completenessText.includes(gate)) fail(`Completeness gate is missing ${gate}.`);
}
for (const unsupportedGate of [
  "lesion.location.trim()",
  "lesion.max_diameter.trim()",
  "lesion.morphology_description.trim()",
  "lesion.handling.trim()",
]) {
  if (completenessText.includes(unsupportedGate)) fail(`Unknown lesion data must remain optional: ${unsupportedGate}.`);
}
for (const fabricatedPrefill of [
  'location: `AI 图像候选区域',
  'max_diameter: "图像模型未提供',
  'morphology_description: "AI 初步倾向',
  'handling: "AI 建议',
]) {
  if (appSource.includes(fabricatedPrefill)) fail(`Unsupported lesion facts must not be written into structured fields: ${fabricatedPrefill}.`);
}

for (const gateName of ["reviewCanSign", "reportCanGenerate"]) {
  const gateText = compact(variable(gateName)?.initializer || appFile);
  if (!gateText.includes("structuredReviewComplete")) fail(`${gateName} must require structuredReviewComplete.`);
}
const signText = compact(functionBody("signLocalReview") || appFile);
const reportText = compact(functionBody("generateLocalReport") || appFile);
if (!signText.includes("!isStructuredReviewComplete(localReviewForm)")) fail("Runtime signing must fail closed on incomplete structured review data.");
if (!reportText.includes("!isStructuredReviewComplete(localReviewForm)")) fail("Runtime report generation must fail closed on incomplete structured review data.");

if (!analysisSource.includes('<option value="not_documented" disabled>')) fail("not_documented must be a disabled placeholder, not a signable UI result.");
for (const value of ["true_polyp", "false_positive", "no_abnormality", "uncertain"]) {
  if (!analysisSource.includes(`<option value="${value}">`)) fail(`Doctor result option ${value} is missing.`);
}
if (!analysisSource.includes('disabled={signed || busy}')) fail("Signed report structured fields must be read-only.");
if (!appSource.includes('readOnly={displayedReviewStatus === "signed"}')) fail("Signed doctor panel must follow the displayed form source, not a background review.");
if (!analysisSource.includes("以下字段持续保持只读") || !analysisSource.includes("所有医生复核字段保持只读")) fail("Signed read-only guidance must remain visible above both review forms.");
if (analysisSource.includes(">补充资料</Button>")) fail("The duplicate supplemental-data shortcut must be removed; the decision select remains authoritative.");

const emptyFormText = compact(variable("emptyReviewForm")?.initializer || appFile);
if (!emptyFormText.includes('doctorResult: "not_documented"') || !emptyFormText.includes("structuredLesions: []")) fail("New forms must start undocumented and empty.");
if (/doctorResult\s*:\s*[^,\n]*ai[_A-Za-z.]*/i.test(appSource)) fail("AI output must not be assigned to doctorResult.");

if (failures.length) {
  failures.forEach((message) => console.error(`FAIL: ${message}`));
  process.exit(1);
}

console.log("Structured doctor-review contract passed (save, reload, dirty state, signed read-only, and formal gates).");
