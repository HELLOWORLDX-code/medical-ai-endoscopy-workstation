import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const desktopRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const appPath = path.join(desktopRoot, "src", "App.tsx");
const source = fs.readFileSync(appPath, "utf8");
const analysisSource = fs.readFileSync(path.join(desktopRoot, "src", "components", "workstation", "analysis.tsx"), "utf8");
const sourceFile = ts.createSourceFile(appPath, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const failures = [];

const compact = (node) => node.getText(sourceFile).replace(/\s+/g, " ");
const fail = (message) => failures.push(message);

function walk(node, predicate, matches = []) {
  if (predicate(node)) matches.push(node);
  ts.forEachChild(node, (child) => {
    walk(child, predicate, matches);
  });
  return matches;
}

function variable(name) {
  return walk(sourceFile, (node) => ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && compact(node.name) === name)[0];
}

function functionBody(name) {
  const declaration = variable(name);
  let initializer = declaration?.initializer;
  if (initializer && ts.isCallExpression(initializer) && ts.isIdentifier(initializer.expression) && compact(initializer.expression) === "useCallback") {
    initializer = initializer.arguments[0];
  }
  if (!initializer || !(ts.isArrowFunction(initializer) || ts.isFunctionExpression(initializer)) || !ts.isBlock(initializer.body)) {
    fail(`Cannot find block-bodied function ${name}.`);
    return null;
  }
  return initializer.body;
}

function hasCall(root, name, argument) {
  return walk(root, (node) => ts.isCallExpression(node)
    && ts.isIdentifier(node.expression)
    && compact(node.expression) === name
    && (argument === undefined || node.arguments.some((item) => compact(item) === argument))).length > 0;
}

function hasIncrement(root, expression) {
  return walk(root, (node) => ts.isBinaryExpression(node)
    && node.operatorToken.kind === ts.SyntaxKind.PlusEqualsToken
    && compact(node.left) === expression
    && compact(node.right) === "1").length > 0;
}

function jsxElements(name) {
  return walk(sourceFile, (node) => (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && compact(node.tagName) === name);
}

function jsxAttribute(element, name) {
  return element.attributes.properties.find((property) => ts.isJsxAttribute(property) && compact(property.name) === name);
}

function attributeExpression(element, name) {
  const attribute = jsxAttribute(element, name);
  return attribute?.initializer && ts.isJsxExpression(attribute.initializer) ? attribute.initializer.expression : null;
}

function callbackCallsDirty(element, attributeName, field) {
  const expression = attributeExpression(element, attributeName);
  if (!expression || !ts.isArrowFunction(expression)) return false;
  return walk(expression.body, (node) => ts.isCallExpression(node)
    && ts.isIdentifier(node.expression)
    && compact(node.expression) === "markReviewDirty"
    && node.arguments.length === 2
    && ts.isStringLiteral(node.arguments[0])
    && compact(node.arguments[0]) === `"${field}"`).length > 0;
}

const dirtyBody = functionBody("markReviewDirty");
if (dirtyBody) {
  for (const [setter, argument] of [
    ["setGeneratedReport", "null"],
    ["setReportGenerating", "false"],
    ["setHistoricalReportLoadingId", "null"],
    ["setReviewSignOpen", "false"],
  ]) {
    if (!hasCall(dirtyBody, setter, argument)) fail(`markReviewDirty must call ${setter}(${argument}).`);
  }
  if (!hasIncrement(dirtyBody, "reviewEditSequence.current")) fail("markReviewDirty must advance the review edit sequence.");
  if (!hasIncrement(dirtyBody, "reportGenerationSequence.current")) fail("markReviewDirty must invalidate in-flight report generation.");
  const formSetter = walk(dirtyBody, (node) => ts.isCallExpression(node) && ts.isIdentifier(node.expression) && compact(node.expression) === "setLocalReviewForm")[0];
  if (!formSetter || !compact(formSetter).includes("stashed: false")) fail("markReviewDirty must clear the saved-review flag.");
}

const doctorEditor = jsxElements("DoctorReviewPanel").find((element) => compact(element).includes("localReviewForm.decision"));
if (!doctorEditor) {
  fail("Cannot find the local DoctorReviewPanel.");
} else {
  for (const [attribute, field] of [["onDecision", "decision"], ["onNote", "note"], ["onReviewedBy", "reviewedBy"], ["onConclusion", "conclusion"]]) {
    if (!callbackCallsDirty(doctorEditor, attribute, field)) fail(`DoctorReviewPanel ${attribute} must dirty ${field}.`);
  }
}

const reportEditor = jsxElements("ReportEditor")[0];
if (!reportEditor) {
  fail("Cannot find ReportEditor.");
} else {
  for (const [attribute, field] of [["onReviewedBy", "reviewedBy"], ["onConclusion", "conclusion"], ["onEvidence", "note"]]) {
    if (!callbackCallsDirty(reportEditor, attribute, field)) fail(`ReportEditor ${attribute} must dirty ${field}.`);
  }
  if (compact(attributeExpression(reportEditor, "canGenerate")) !== "reportCanGenerate") fail("ReportEditor generation must use reportCanGenerate.");
  if (compact(attributeExpression(reportEditor, "reviewSaved")) !== "reviewSaved") fail("ReportEditor signing must use the unified reviewSaved state.");
  const signHandler = attributeExpression(reportEditor, "onSignReview");
  if (!signHandler || !compact(signHandler).includes("if (reviewCanSign)")) fail("Opening the sign dialog must be gated by reviewCanSign.");
}

const reviewSaved = variable("reviewSaved")?.initializer;
if (!reviewSaved || !compact(reviewSaved).includes("localReviewForm.stashed") || !compact(reviewSaved).includes("reviewSourceMatchesCurrent")) {
  fail("reviewSaved must require the screen form to match its current backend source.");
}

const sourceMatch = variable("reviewSourceMatchesCurrent")?.initializer;
for (const identityGate of [
  "reviewFormBinding.reviewId === localCase.review.review_id",
  "reviewFormBinding.revision === localCase.review.revision",
  "reviewFormBinding.aiRunId === (localCase.review.ai_run_id || null)",
  "localCase.review.ai_run_id === localAiRunId",
]) {
  if (!sourceMatch || !compact(sourceMatch).includes(identityGate)) fail(`Screen review source match is missing ${identityGate}.`);
}

const signGate = variable("reviewCanSign")?.initializer;
if (!signGate || !compact(signGate).includes("reviewSaved") || !compact(signGate).includes('localCase?.review?.sign_status === "draft"') || !compact(signGate).includes('localReviewForm.decision !== "pending"')) {
  fail("reviewCanSign must require a saved, decided draft review.");
}

const reportGate = variable("reportCanGenerate")?.initializer;
if (!reportGate || !compact(reportGate).includes("reviewSaved") || !compact(reportGate).includes('localCase?.review?.sign_status === "signed"') || !compact(reportGate).includes('localReviewForm.decision !== "pending"')) {
  fail("reportCanGenerate must require the saved current form and a signed review.");
}
if (!source.includes("analysisBusy={caseAnalysisBusy}") || !source.includes("hasReviewSource={Boolean(reviewFormBinding || localCase?.review)}")) {
  fail("ReportEditor must receive analysis activity and review-source synchronization state.");
}
for (const reportBlocker of [
  'analysisBusy ? "病例图像或 OCR 分析仍在进行中。"',
  'hasReviewSource && !reviewSynchronized ? "当前可见表单与病例库复核版本未同步',
  'reviewStatus !== "signed" ? "当前复核版本尚未完成本地确认。"',
  '!structuredReviewComplete ? "结构化医生结果、病灶信息或随访处置建议尚未补全。"',
]) {
  if (!analysisSource.includes(reportBlocker)) fail(`Report generation blocker is not explained: ${reportBlocker}`);
}
if (!analysisSource.includes('onClick={canGenerate ? onGenerate : onOpenReview}') || !analysisSource.includes('canGenerate ? "生成正式报告" : "去医生复核"')) {
  fail("The formal report action must retain the aggregate canGenerate gate and route incomplete work to doctor review.");
}

const signBody = functionBody("signLocalReview");
if (signBody && (!compact(signBody).includes("!reviewSaved") || !compact(signBody).includes("review.review_id !== reviewFormBinding.reviewId") || !compact(signBody).includes("review.revision !== reviewFormBinding.revision") || !compact(signBody).includes('review.sign_status !== "draft"'))) {
  fail("signLocalReview must reject dirty, source-mismatched, and non-draft reviews.");
}

const generateBody = functionBody("generateLocalReport");
if (generateBody && (!compact(generateBody).includes("!reviewSaved") || !compact(generateBody).includes('matchingReview.sign_status !== "signed"') || !compact(generateBody).includes('localReviewForm.decision === "pending"'))) {
  fail("generateLocalReport must reject dirty, unsigned, or undecided reviews.");
}

const saveBody = functionBody("saveLocalReview");
if (saveBody) {
  const saveText = compact(saveBody);
  if (!saveText.includes("previous_review_id: reviewFormBinding?.reviewId")) {
    fail("saveLocalReview must derive previous_review_id from the visible form binding.");
  }
  if (saveText.includes("previous_review_id: localCase.review?.review_id")) {
    fail("saveLocalReview must not attach visible form content to the latest backend review implicitly.");
  }
  for (const lineageGate of [
    "reviewFormBinding.reviewId === backendReview.review_id",
    "reviewFormBinding.revision === backendReview.revision",
    "reviewFormBinding.aiRunId === (backendReview.ai_run_id || null)",
    "reviewFormBinding.aiRunId === localAiRunId",
    "if (!reviewLineageMatches)",
  ]) {
    if (!saveText.includes(lineageGate)) fail(`saveLocalReview lineage guard is missing ${lineageGate}.`);
  }
  if (!saveText.includes("请从病例列表显式重新读取当前病例后再编辑")) {
    fail("A lineage mismatch must instruct the user to explicitly reload the case.");
  }
}

const appText = source.replace(/\s+/g, " ");
if (!appText.includes("setReviewFormBinding(reviewToBinding(saved))")) fail("Successful review save must synchronize the screen form binding.");
if (!appText.includes("setLocalReviewForm(detail.review ? reviewToForm(detail.review) : restoredPrefill ? competitionPrefillReviewToForm(restoredPrefill) : emptyReviewForm()); setReviewFormBinding(reviewToBinding(detail.review))")) fail("Explicit case reload must synchronize the persisted form or exact case-package prefill with the source binding.");
if (appText.includes("api.getCase(targetExamId).then((detail) =>") && appText.includes("setReviewFormBinding(reviewToBinding(detail.review))")) {
  const reportRefresh = compact(functionBody("generateLocalReport"));
  if (reportRefresh.includes("setReviewFormBinding")) fail("Background report-list refresh must not rebind the visible review form.");
}

for (const name of ["saveLocalReview", "signLocalReview"]) {
  const body = functionBody(name);
  if (body && (!compact(body).includes("const editSequence = reviewEditSequence.current") || !compact(body).includes("editSequence === reviewEditSequence.current"))) {
    fail(`${name} must not mark a subsequently edited form as saved.`);
  }
}

const selectionBody = functionBody("requestCaseSelection");
if (!selectionBody || !compact(selectionBody).includes("hasUnsavedReviewChanges") || !compact(selectionBody).includes('setPendingWorkspaceAction({ kind: "case", caseId: id })')) {
  fail("Case switching must pause when the visible doctor review has unsaved edits.");
}
const importBody = functionBody("requestImportCenter");
if (!importBody || !compact(importBody).includes("hasUnsavedReviewChanges") || !compact(importBody).includes('setPendingWorkspaceAction({ kind: "import" })')) {
  fail("Importing new material must pause when the visible doctor review has unsaved edits.");
}
const discardBody = functionBody("discardReviewChangesAndContinue");
if (!discardBody || !compact(discardBody).includes("setLocalReviewForm(reviewToForm(localCase?.review))") || !compact(discardBody).includes("setReviewFormBinding(reviewToBinding(localCase?.review))")) {
  fail("Discarding local edits must restore the last persisted review instead of deleting review history.");
}
if (!source.includes('window.addEventListener("beforeunload", warnBeforeUnload)')) {
  fail("Unsaved doctor review edits must warn before the desktop window closes.");
}
if (!source.includes('onSelect={requestCaseSelection}') || !source.includes('onOpenImport={requestImportCenter}') || !source.includes('onImport={requestImportCenter}')) {
  fail("All visible case-selection and import entrances must use the unsaved-review guard.");
}
if (!source.includes('open={Boolean(pendingWorkspaceAction)}') || !source.includes('confirmLabel="放弃修改并继续"')) {
  fail("Unsaved review changes must have an explicit discard confirmation dialog.");
}

if (failures.length) {
  for (const message of failures) console.error(`FAIL: ${message}`);
  process.exit(1);
}

console.log("Review dirty-state contract passed (form source identity, refresh isolation, save/sign races, sign/report gates).");
