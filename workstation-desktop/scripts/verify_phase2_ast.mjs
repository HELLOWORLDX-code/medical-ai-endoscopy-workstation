import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const desktopRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const appPath = path.join(desktopRoot, "src", "App.tsx");
const source = fs.readFileSync(appPath, "utf8");
const sourceFile = ts.createSourceFile(appPath, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);

const failures = [];
const fail = (message) => failures.push(message);
const nodeText = (node) => node.getText(sourceFile).replace(/\s+/g, " ");

function walk(node, predicate, matches = []) {
  if (predicate(node)) matches.push(node);
  ts.forEachChild(node, (child) => {
    walk(child, predicate, matches);
  });
  return matches;
}

function functionBody(name) {
  const declarations = walk(sourceFile, (node) => ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.name.getText(sourceFile) === name);
  const declaration = declarations.find((node) => node.initializer);
  const initializer = declaration?.initializer;
  const callback = initializer && ts.isCallExpression(initializer)
    && ts.isIdentifier(initializer.expression) && initializer.expression.text === "useCallback"
    ? initializer.arguments[0]
    : initializer;
  if (!declaration || !callback || !(ts.isArrowFunction(callback) || ts.isFunctionExpression(callback)) || !ts.isBlock(callback.body)) {
    fail(`Cannot find block-bodied function ${name}.`);
    return null;
  }
  return callback.body;
}

function variableInitializerText(name) {
  const declaration = walk(sourceFile, (node) => ts.isVariableDeclaration(node)
    && ts.isIdentifier(node.name)
    && node.name.text === name).find((node) => node.initializer);
  return declaration?.initializer ? nodeText(declaration.initializer) : "";
}

function unwrapExpression(expression) {
  return ts.isParenthesizedExpression(expression) ? unwrapExpression(expression.expression) : expression;
}

function conjunctionTerms(expression) {
  const unwrapped = unwrapExpression(expression);
  if (ts.isBinaryExpression(unwrapped) && unwrapped.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) {
    return [...conjunctionTerms(unwrapped.left), ...conjunctionTerms(unwrapped.right)];
  }
  return [unwrapped];
}

function isComparison(term, left, operator, right) {
  return ts.isBinaryExpression(term)
    && term.operatorToken.kind === operator
    && nodeText(term.left) === left
    && nodeText(term.right) === right;
}

function hasGuardedIf(root, specification) {
  return walk(root, ts.isIfStatement).some((statement) => {
    return matchesGuard(statement.expression, specification);
  });
}

function matchesGuard(expression, specification) {
  const terms = conjunctionTerms(expression);
  const comparisons = specification.comparisons ?? [];
  const identifiers = specification.identifiers ?? [];
  return comparisons.every(([left, operator, right]) => terms.some((term) => isComparison(term, left, operator, right)))
    && identifiers.every((identifier) => terms.some((term) => nodeText(term) === identifier));
}

function hasGuardedCall(root, specification, callName) {
  return walk(root, ts.isIfStatement).some((statement) => {
    return matchesGuard(statement.expression, specification) && hasCall(statement.thenStatement, callName);
  });
}

function isDirectGuardedCall(call, specification) {
  const expressionStatement = call.parent;
  if (!ts.isExpressionStatement(expressionStatement)) return false;
  const parent = expressionStatement.parent;
  if (ts.isIfStatement(parent) && parent.thenStatement === expressionStatement) {
    return matchesGuard(parent.expression, specification);
  }
  if (ts.isBlock(parent) && ts.isIfStatement(parent.parent) && parent.parent.thenStatement === parent) {
    return matchesGuard(parent.parent.expression, specification);
  }
  return false;
}

function allPostAwaitCallsAreDirectlyGuarded(root, callName, specification) {
  const awaits = walk(root, ts.isAwaitExpression);
  if (!awaits.length) return false;
  const firstAwait = awaits[0].getStart(sourceFile);
  const calls = walk(root, (node) => ts.isCallExpression(node)
    && ts.isIdentifier(node.expression)
    && node.expression.text === callName
    && node.getStart(sourceFile) > firstAwait);
  return calls.length > 0 && calls.every((call) => isDirectGuardedCall(call, specification));
}

function allMatchingCallsAreDirectlyGuarded(root, callName, argumentText, specification) {
  const calls = walk(root, (node) => ts.isCallExpression(node)
    && ts.isIdentifier(node.expression)
    && node.expression.text === callName
    && node.arguments.length === 1
    && nodeText(node.arguments[0]) === argumentText);
  return calls.length > 0 && calls.every((call) => isDirectGuardedCall(call, specification));
}

function hasStaleReturnBeforeCall(block, sequence, callName) {
  const staleComparisons = [
    ["operation", ts.SyntaxKind.ExclamationEqualsEqualsToken, `${sequence}.current`],
    ["selection", ts.SyntaxKind.ExclamationEqualsEqualsToken, "caseSelectionSequence.current"],
  ];
  const statements = [...block.statements];
  const staleIndex = statements.findIndex((statement) => ts.isIfStatement(statement)
    && staleComparisons.every(([left, operator, right]) => walk(statement.expression, (node) => isComparison(node, left, operator, right)).length > 0)
    && (ts.isReturnStatement(statement.thenStatement)
      || ts.isBlock(statement.thenStatement)
        && statement.thenStatement.statements.length === 1
        && ts.isReturnStatement(statement.thenStatement.statements[0])));
  const protectedCallIndex = statements.findIndex((statement) => hasCall(statement, callName));
  return staleIndex >= 0 && protectedCallIndex > staleIndex;
}

function hasCall(root, name) {
  return walk(root, ts.isCallExpression).some((call) => {
    if (ts.isIdentifier(call.expression)) return call.expression.text === name;
    return ts.isPropertyAccessExpression(call.expression) && call.expression.name.text === name;
  });
}

function hasCallWithArgument(root, name, argumentText) {
  return walk(root, (node) => ts.isCallExpression(node)
    && ts.isIdentifier(node.expression)
    && node.expression.text === name
    && node.arguments.length >= 1
    && nodeText(node.arguments[0]) === argumentText).length > 0;
}

function assert(condition, message) {
  if (!condition) fail(message);
}

function assertImportGuard(name, mediaKind) {
  const body = functionBody(name);
  if (!body) return;
  const pickerName = name === "importLocalImage" ? "chooseLocalMediaBatch" : "chooseLocalMedia";
  const picker = walk(body, (node) => ts.isAwaitExpression(node)
    && ts.isCallExpression(node.expression)
    && ts.isIdentifier(node.expression.expression)
    && node.expression.expression.text === pickerName
    && node.expression.arguments.length === 1
    && ts.isStringLiteral(node.expression.arguments[0])
    && node.expression.arguments[0].text === mediaKind)[0];
  assert(Boolean(picker), `${name} must await ${pickerName}("${mediaKind}").`);
  if (!picker) return;
  const beforePicker = (node) => node.getStart(sourceFile) < picker.getStart(sourceFile);
  for (const sequence of ["reportGenerationSequence", "fusionConfirmationSequence", "historicalReportSequence"]) {
    assert(walk(body, (node) => ts.isBinaryExpression(node)
      && node.operatorToken.kind === ts.SyntaxKind.PlusEqualsToken
      && nodeText(node.left) === `${sequence}.current`
      && nodeText(node.right) === "1"
      && beforePicker(node)).length > 0, `${name} must increment ${sequence} before the native picker await.`);
  }
  for (const [setter, expectedArgument] of [["setReportGenerating", "false"], ["setFusionConfirming", "false"], ["setHistoricalReportLoadingId", "null"]]) {
    assert(walk(body, (node) => ts.isCallExpression(node)
      && ts.isIdentifier(node.expression)
      && node.expression.text === setter
      && node.arguments.length === 1
      && nodeText(node.arguments[0]) === expectedArgument
      && beforePicker(node)).length > 0, `${name} must call ${setter}(${expectedArgument}) before the native picker await.`);
  }
}

function assertTryGuard(name, sequence, successFragment, successSetter, finalSetter, nestedFragment) {
  const body = functionBody(name);
  if (!body) return;
  const attempt = walk(body, ts.isTryStatement)[0];
  assert(Boolean(attempt), `${name} must contain a guarded try/catch/finally.`);
  if (!attempt) return;
  const common = { comparisons: [
    ["operation", ts.SyntaxKind.EqualsEqualsEqualsToken, `${sequence}.current`],
    ["selection", ts.SyntaxKind.EqualsEqualsEqualsToken, "caseSelectionSequence.current"],
  ] };
  assert(hasGuardedIf(attempt.tryBlock, { ...common, identifiers: [successFragment] }), `${name} success path is missing its operation-and-selection guard.`);
  assert(hasGuardedCall(attempt.tryBlock, { ...common, identifiers: [successFragment] }, successSetter), `${name} success path must update ${successSetter} inside its guard.`);
  assert(allPostAwaitCallsAreDirectlyGuarded(attempt.tryBlock, successSetter, { ...common, identifiers: [successFragment] }), `${name} must not write ${successSetter} after await outside its direct success guard.`);
  assert(Boolean(attempt.catchClause?.block) && hasGuardedIf(attempt.catchClause.block, common), `${name} catch path is missing its operation-and-selection guard.`);
  assert(Boolean(attempt.catchClause?.block) && hasGuardedCall(attempt.catchClause.block, common, "notify"), `${name} catch path must notify only inside its guard.`);
  assert(Boolean(attempt.finallyBlock) && hasGuardedIf(attempt.finallyBlock, common), `${name} finally path is missing its operation-and-selection guard.`);
  assert(hasGuardedCall(attempt.finallyBlock, common, finalSetter), `${name} finally path must clear ${finalSetter} inside the guard.`);
  const finalArgument = finalSetter === "setHistoricalReportLoadingId" ? "null" : "false";
  assert(allMatchingCallsAreDirectlyGuarded(body, finalSetter, finalArgument, common), `${name} must not clear ${finalSetter} outside its direct finally guard.`);
  if (nestedFragment) {
    assert(hasCall(attempt.tryBlock, "getCase"), `${name} must refresh its case detail after report generation.`);
    assert(hasGuardedIf(attempt.tryBlock, { ...common, comparisons: [...common.comparisons, ["detail.exam_id", ts.SyntaxKind.EqualsEqualsEqualsToken, nestedFragment]] }), `${name} nested case refresh is missing its operation-and-selection guard.`);
    assert(hasGuardedCall(attempt.tryBlock, { ...common, comparisons: [...common.comparisons, ["detail.exam_id", ts.SyntaxKind.EqualsEqualsEqualsToken, nestedFragment]] }, "setLocalCase"), `${name} nested case refresh must update the case only inside its guard.`);
    assert(allPostAwaitCallsAreDirectlyGuarded(attempt.tryBlock, "setLocalCase", { ...common, comparisons: [...common.comparisons, ["detail.exam_id", ts.SyntaxKind.EqualsEqualsEqualsToken, nestedFragment]] }), `${name} must not update the nested case refresh outside its direct guard.`);
  }
}

function assertWriteOperation(name, sequence, inFlight, savingSetter, successMode) {
  const body = functionBody(name);
  if (!body) return;
  assert(hasGuardedIf(body, { comparisons: [[`${inFlight}.current`, ts.SyntaxKind.ExclamationEqualsEqualsToken, "null"]] }), `${name} must reject a duplicate in-flight save.`);
  assert(walk(body, (node) => ts.isPrefixUnaryExpression(node)
    && node.operator === ts.SyntaxKind.PlusPlusToken
    && nodeText(node.operand) === `${sequence}.current`).length > 0, `${name} must allocate a save operation sequence.`);
  assert(walk(body, (node) => ts.isBinaryExpression(node)
    && node.operatorToken.kind === ts.SyntaxKind.EqualsToken
    && nodeText(node.left) === `${inFlight}.current`
    && nodeText(node.right) === "operation").length > 0, `${name} must retain its active save operation.`);
  const attempt = walk(body, ts.isTryStatement)[0];
  assert(Boolean(attempt), `${name} must contain a guarded try/catch/finally.`);
  if (!attempt) return;
  const equalGuard = { comparisons: [
    ["operation", ts.SyntaxKind.EqualsEqualsEqualsToken, `${sequence}.current`],
    ["selection", ts.SyntaxKind.EqualsEqualsEqualsToken, "caseSelectionSequence.current"],
  ] };
  if (successMode === "stale-return") {
    assert(hasStaleReturnBeforeCall(attempt.tryBlock, sequence, "setLocalCase"), `${name} must return on a stale response before updating the case.`);
    assert(hasStaleReturnBeforeCall(attempt.tryBlock, sequence, "setCaseDialogOpen"), `${name} must return on a stale response before closing the case dialog.`);
    assert(hasStaleReturnBeforeCall(attempt.tryBlock, sequence, "notify"), `${name} must return on a stale response before showing a success notice.`);
  } else {
    assert(hasGuardedCall(attempt.tryBlock, equalGuard, "setLocalCase"), `${name} success path must update the case only inside its guard.`);
    assert(hasGuardedCall(attempt.tryBlock, equalGuard, "notify"), `${name} success path must notify only inside its guard.`);
    assert(allPostAwaitCallsAreDirectlyGuarded(attempt.tryBlock, "setLocalCase", equalGuard), `${name} must not update the case after await outside its direct guard.`);
  }
  assert(Boolean(attempt.catchClause?.block) && hasGuardedIf(attempt.catchClause.block, equalGuard), `${name} catch path must be bound to its operation and selected case.`);
  assert(Boolean(attempt.catchClause?.block) && hasGuardedCall(attempt.catchClause.block, equalGuard, "notify"), `${name} catch path must notify only inside its guard.`);
  assert(Boolean(attempt.finallyBlock) && hasGuardedIf(attempt.finallyBlock, equalGuard), `${name} finally path must be bound to its operation and selected case.`);
  assert(hasGuardedCall(attempt.finallyBlock, equalGuard, savingSetter), `${name} finally path must clear ${savingSetter} inside the guard.`);
  assert(allMatchingCallsAreDirectlyGuarded(body, savingSetter, "false", equalGuard), `${name} must not clear ${savingSetter} outside its direct finally guard.`);
}

function assertWorkspaceWriteInvalidation() {
  const body = functionBody("invalidateWorkspaceWrites");
  if (!body) return;
  for (const sequence of ["caseListSequence", "caseCreateSequence", "reviewSaveSequence", "videoReviewSaveSequence"]) {
    assert(walk(body, (node) => ts.isBinaryExpression(node)
      && node.operatorToken.kind === ts.SyntaxKind.PlusEqualsToken
      && nodeText(node.left) === `${sequence}.current`
      && nodeText(node.right) === "1").length > 0, `Workspace switching must invalidate ${sequence}.`);
  }
  for (const setter of ["setCaseSaving", "setReviewSaving", "setVideoReviewSaving"]) {
    assert(walk(body, (node) => ts.isCallExpression(node)
      && ts.isIdentifier(node.expression)
      && node.expression.text === setter
      && node.arguments.length === 1
      && nodeText(node.arguments[0]) === "false").length > 0, `Workspace switching must clear ${setter}.`);
  }
  for (const name of ["loadLocalImage", "loadLocalReport", "loadLocalVideo", "selectSidebarCase"]) {
    const operation = functionBody(name);
    assert(Boolean(operation) && hasCall(operation, "invalidateWorkspaceWrites"), `${name} must invalidate active writes when the workspace changes.`);
  }
}

function assertManualImportBindingIsExplicit() {
  for (const name of ["loadLocalImage", "loadLocalReport"]) {
    const body = functionBody(name);
    if (!body) continue;
    const text = nodeText(body);
    assert(text.includes('setSelectedId(effectiveBoundCase?.exam_id || demoPrefill?.caseInfo.examId || "")'), `${name} must preserve an explicit binding only when it agrees with an exact reviewed-case package binding.`);
    assert(text.includes("setLocalCase(effectiveBoundCase || null)"), `${name} must detach media from an unrelated selected case.`);
    assert(text.includes("competitionPrefillForPath(sourcePath, sourceSha256)"), `${name} may only add an automatic case binding through the SHA-256 verified case matcher.`);
  }
  assert(source.includes("await loadLocalImage(newlyImported[0].sourcePath, operation, boundCase)"), "Multi-image import must pass its captured case binding explicitly.");
  assert(source.includes("await loadLocalReport(sourcePath, operation, boundCase)"), "Report import must pass its captured case binding explicitly.");

  const videoBody = functionBody("loadLocalVideo");
  assert(Boolean(videoBody) && nodeText(videoBody).includes('setSelectedId(boundCase?.exam_id || "")'), "Video import must preserve the explicitly captured current examination binding.");
  assert(Boolean(videoBody) && nodeText(videoBody).includes("setLocalCase(boundCase || null)"), "Video import must bind to the current case and only remain unbound when no case was selected.");
}

function assertPendingDecisionCannotConfirmOrReport() {
  const signReview = functionBody("signLocalReview");
  const reportGate = variableInitializerText("reportCanGenerate");
  assert(Boolean(signReview) && nodeText(signReview).includes('localReviewForm.decision === "pending"'), "Doctor confirmation must explicitly reject a pending decision.");
  assert(Boolean(signReview) && nodeText(signReview).includes("不能完成本地确认"), "Pending doctor decisions must receive an actionable confirmation warning.");
  assert(source.includes('decisionReady={localReviewForm.decision !== "pending"}'), "Report editor must receive the pending-decision gate.");
  assert(reportGate.includes('localReviewForm.decision !== "pending"') && reportGate.includes("reviewSaved"), "Report generation must require a non-pending saved doctor decision.");
}

for (const [name, mediaKind] of [["importLocalImage", "endoscopy-image"], ["importLocalReport", "report-document"], ["importLocalVideo", "endoscopy-video"]]) {
  assertImportGuard(name, mediaKind);
}

assertTryGuard("generateLocalReport", "reportGenerationSequence", "responseMatchesRequest", "setGeneratedReport", "setReportGenerating", "targetExamId");
assertTryGuard("confirmCurrentFusion", "fusionConfirmationSequence", "matches", "setFusionConfirmation", "setFusionConfirming");
assertTryGuard("openHistoricalReport", "historicalReportSequence", "matches", "setGeneratedReport", "setHistoricalReportLoadingId");
assertWriteOperation("createLocalCase", "caseCreateSequence", "caseCreateInFlight", "setCaseSaving", "stale-return");
assertWriteOperation("saveLocalReview", "reviewSaveSequence", "reviewSaveInFlight", "setReviewSaving", "guarded-call");
assertWriteOperation("saveVideoKeyframeReview", "videoReviewSaveSequence", "videoReviewSaveInFlight", "setVideoReviewSaving", "guarded-call");
assertWorkspaceWriteInvalidation();
assertManualImportBindingIsExplicit();
assertPendingDecisionCannotConfirmOrReport();

if (failures.length) {
  for (const message of failures) console.error(`FAIL: ${message}`);
  process.exitCode = 1;
} else {
  console.log("Phase-two TypeScript AST contract checks passed.");
}
