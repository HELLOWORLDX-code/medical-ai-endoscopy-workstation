import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const rust = readFileSync(join(root, "src-tauri", "src", "main.rs"), "utf8");
const app = readFileSync(join(root, "src", "App.tsx"), "utf8");
const settings = readFileSync(join(root, "src", "components", "workstation", "settings.tsx"), "utf8");
const bridge = readFileSync(join(root, "src", "lib", "cloud-ai-api.ts"), "utf8");
const contextBuilder = readFileSync(join(root, "src", "lib", "cloud-ai-context.ts"), "utf8");
const localApi = readFileSync(join(root, "src", "lib", "local-api.ts"), "utf8");
const tauriConfig = readFileSync(join(root, "src-tauri", "tauri.conf.json"), "utf8");
const store = readFileSync(join(root, "..", "EndoscopyAI_Software", "core", "exam_store.py"), "utf8");
const caseService = readFileSync(join(root, "..", "backend_api", "case_service.py"), "utf8");
const schemas = readFileSync(join(root, "..", "backend_api", "schemas.py"), "utf8");
const evidenceFusion = readFileSync(join(root, "..", "backend_api", "evidence_fusion.py"), "utf8");

const checks = [
  [rust.includes('endpoint: "https://api.deepseek.com/chat/completions"') && rust.includes('endpoint: "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"') && rust.includes('endpoint: "https://open.bigmodel.cn/api/paas/v4/chat/completions"'), "reviewed provider endpoints must be fixed in Rust"],
  [rust.includes('validate_cloud_ai_credentials') && rust.includes('cloud_ai_provider'), "provider and model allowlists must be enforced in Rust"],
  [rust.includes('validate_public_https_endpoint') && rust.includes('host == "localhost"'), "custom provider endpoint must reject local or non-HTTPS addresses"],
  [rust.includes("contains_sensitive_identifier(text)"), "backend sensitive identifier guard is required"],
  [rust.includes("normalize_cloud_ai_structured_draft(&content, &request.deidentified_text)") && rust.includes("cloud_field_rejection_reason"), "each cloud draft field must be validated against the approved local evidence"],
  [rust.includes("validation_warnings") && rust.includes("字段未采用") && rust.includes("recommendations.clear()"), "unsafe cloud fields must be dropped individually with an explainable warning instead of rejecting the whole response"],
  [rust.includes("证据确实不足时，结论可以为空") && rust.includes("不能把推测写成事实") && rust.includes("不能只写“结合医生意见”"), "cloud prompt must prevent generic filler and unsupported facts when evidence is insufficient"],
  [rust.includes("factReferences") && rust.includes("source_fact_ids") && rust.includes("OCR 标记为尚未确认同次检查时"), "cloud prompt and validator must preserve local fact attribution and unconfirmed OCR boundaries"],
  [rust.includes("enforce_cloud_source_attribution") && rust.includes("云端返回把医学信息错误归因") && rust.includes("[图像AI]") && rust.includes("[OCR]"), "Rust must reject missing or cross-attributed cloud evidence"],
  [rust.includes("SAFE_COMPOSITE_LINES") && rust.includes("云端返回的综合段落超出受控表述范围"), "composite cloud lines must use a closed non-clinical allowlist"],
  [rust.includes("is_cloud_section_heading") && rust.includes("== heading"), "cloud section headings must occupy their own line and reject appended claims"],
  [rust.includes("is_extractive_source_line") && rust.includes("strip_evidence_list_prefix") && rust.includes("full_line == exact_candidate") && rust.includes("field_value == Some(exact_candidate)"), "extractive matching must preserve exact source punctuation, counts, measurements, and field values"],
  [rust.includes("*allowed == composite"), "closed composite lines must also be copied exactly"],
  [rust.includes("ocr_structured_source") && rust.includes("rule_source") && rust.includes('("[规则]", rule_source)'), "OCR fields and local-rule evidence must use separate attribution scopes"],
  [rust.includes("【本地多源融合结论】") && rust.includes('("[融合]", fusion_source)') && rust.includes("尚未确认同次检查的融合结论"), "cloud fusion citations must be source-bound and require confirmed same-exam evidence"],
  [rust.includes('provider_label == "DeepSeek"') && rust.includes('body["thinking"] = json!({ "type": "disabled" })'), "DeepSeek evidence requests must disable paid reasoning output"],
  [rust.includes("external_client"), "external AI must not use the loopback backend client"],
  [rust.includes("cloud_ai_inflight") && rust.includes("claim_cloud_ai_request") && rust.includes("CloudAiInFlightGuard") && rust.includes("impl Drop for CloudAiInFlightGuard"), "desktop layer must hold an in-flight reservation until an external cloud request finishes"],
  [rust.includes("cloud_ai_inflight_key") && rust.includes("request.input_sha256") && rust.includes("相同的脱敏证据正在生成建议草稿"), "identical cloud evidence must be coalesced without logging outbound plaintext"],
  [tauriConfig.includes("connect-src 'self' ipc: http://ipc.localhost"), "Tauri IPC must be explicitly allowed by the production CSP"],
  [settings.includes("本次将发送以下全部文字"), "each request must preview the complete outbound text"],
  [settings.includes("我已逐项检查"), "each request must require explicit deidentification confirmation"],
  [app.includes("cloudAiRequestSequence.current"), "stale AI responses must be invalidated"],
  [(() => { const start = app.indexOf("const currentCloudAiContextId"); const end = app.indexOf("cloudAiContextIdRef.current", start); return start >= 0 && end > start && !app.slice(start, end).includes("localReviewForm"); })(), "ordinary review-form keystrokes must not invalidate an in-flight cloud request"],
  [app.includes("requestReviewEditSequence") && app.includes("reviewChangedDuringRequest") && app.includes("系统没有自动覆盖"), "doctor edits made during generation must preserve the returned draft without automatic overwrite"],
  [app.includes("aiAssistWarnings={reportCloudAiDraft?.validationWarnings || []}") && app.includes("aiAssistRequestId="), "field-level validation warnings and request identity must be visible in the report UI"],
  [app.includes("cloudAiRequestInFlightRef.current") && app.includes("cloudAiRequestInFlightRef.current = true") && app.includes("cloudAiRequestInFlightRef.current = false"), "frontend must synchronously suppress rapid duplicate cloud-assistance clicks"],
  [app.includes("当前资料不会自动带入下一病例") || app.includes("requestContextId !== cloudAiContextIdRef.current"), "AI result must be bound to the current local analysis context"],
  [rust.includes("authenticated_request(") && rust.includes('"purpose": "doctor_report_wording"'), "Tauri must audit the actual cloud response through its private backend channel"],
  [/assert!\(\s*!allowed_request\(\s*"POST",\s*"\/api\/v1\/cases\/exam_0123\/external-ai\/drafts"\s*\)\s*\)/s.test(rust), "generic WebView proxy must not be able to forge cloud drafts"],
  [["DeepSeek", "通义千问", "智谱 GLM", "OpenAI 兼容服务"].every((provider) => schemas.includes(`"${provider}"`)), "every desktop cloud provider must be accepted by the local audit schema"],
  [schemas.includes("require_provider_model_pair") && schemas.includes("模型与所选云端 AI 服务商不匹配"), "local audit must enforce provider/model pairing"],
  [app.includes("cloudAiAutoFillRequestedRef") && app.includes("adoptCloudAiDraftIntoReview") && app.includes("recordExternalAiAdoption") && localApi.includes("external-ai-adoptions"), "confirmed paid-AI autofill must be audited before entering the editable review draft"],
  [app.includes("CLOUD_AI_REVIEW_MARKER") && app.includes("CLOUD_AI_EVIDENCE_MARKER") && app.includes("setReviewSignOpen(false)") && app.includes("setGeneratedReport(null)") && !app.includes("setLocalReviewForm(prefilled)"), "cloud-AI autofill must replace only generated boilerplate with an unsigned editable draft and invalidate any older report"],
  [app.includes("requestContextId !== cloudAiContextIdRef.current"), "cloud response must be discarded after a case or review-context change"],
  [app.includes("cloudAiAssistDraft?.contextId === currentCloudAiContextId") && app.includes("visibleCloudAiAssistDraft?.content"), "stale cloud drafts must also be hidden at render time"],
  [app.includes("buildDeidentifiedCloudAiEvidence") && contextBuilder.includes("【本地图像AI证据】") && contextBuilder.includes("【OCR结构化证据】") && contextBuilder.includes("【医生复核文字】"), "cloud assistance must use one source-labelled evidence package"],
  [contextBuilder.includes("【本地多源融合结论】") && contextBuilder.includes("input.ocrFusionConfirmed ? input.fusionSummary : null") && app.includes("fusionSummary: currentFusionConfirmed ? fusionConfirmation?.fusion_summary : null"), "cloud context must include only the current confirmed deterministic fusion summary"],
  [contextBuilder.includes("为防止错误融合，本次不发送 OCR 所见、诊断、规则或建议") && !contextBuilder.includes("raw_text") && contextBuilder.includes("redactIdentifiers"), "cloud evidence must redact identity/raw OCR and omit unconfirmed OCR content"],
  [contextBuilder.includes("MAX_OUTBOUND_CHARS = 11_500") && contextBuilder.includes("slice(0, 8)") && contextBuilder.includes("slice(0, 6)"), "cloud evidence must stay below the Rust request limit under large cases"],
  [app.includes("persistence?.exam_id === localCase.exam_id") && app.includes("ocrAnalysis.result.persistence.ocr_document_id === localOcrDocumentId"), "cloud evidence selection must bind analysis IDs to the current exam"],
  [app.includes('localOcrDocumentId || "no-ocr"') && app.includes('currentFusionConfirmed ? fusionConfirmation?.confirmation_id : "no-fusion"'), "stale cloud responses must be invalidated when OCR or fusion evidence changes"],
  [app.includes("fusionConfirmation?.exam_id === localCase.exam_id") && app.includes("ocrFusionConfirmed: Boolean(currentOcrEvidence && currentFusionConfirmed)"), "OCR fusion sent to cloud must also be bound to the current exam"],
  [app.includes("fusionConfirmed={currentFusionConfirmed}") && app.includes("!(localAiRunId && localOcrDocumentId) || currentFusionConfirmed"), "report readiness must require current-exam fusion only when image AI and OCR evidence coexist"],
  [bridge.includes("CloudAiEvidenceSource") && app.includes('sourceType: "ocr_document"') && app.includes('sourceType: "video_review_bundle"'), "cloud report assistance must support audited image, OCR, and video evidence sources"],
  [bridge.includes("ai_run_id: request.source ? undefined : request.aiRunId"), "browser audit transport must send exactly one legacy or generic evidence source"],
  [rust.includes("struct CloudAiEvidenceSource") && rust.includes("if request.source.is_some() { Value::Null }"), "Tauri must forward exactly one generic evidence source to the local audit API"],
  [contextBuilder.includes("【本地视频 AI 结构化证据】") && contextBuilder.includes("includeOcrNarrative: false") && !contextBuilder.includes("segment.box"), "cloud evidence must exclude OCR source narrative and video frame coordinates"],
  [store.includes("CREATE TABLE IF NOT EXISTS external_ai_source_drafts") && store.includes("CREATE TABLE IF NOT EXISTS external_ai_source_adoptions"), "SQLite must keep immutable generic-source draft and adoption records"],
  [store.includes("CREATE TABLE IF NOT EXISTS external_ai_drafts") && store.includes("CREATE TABLE IF NOT EXISTS external_ai_adoptions"), "SQLite must keep immutable draft and adoption records"],
  [store.includes("EXTERNAL_AI_ADOPTION_HASH_MISMATCH"), "doctor adoption must bind to the original output hash"],
  [caseService.includes('evidence["external_ai_drafts"]') && app.includes("reportVisibleReviewText") && app.includes("setAdoptedCloudAiDraftId"), "cloud references must remain in immutable audit metadata instead of polluting editable doctor text"],
  [caseService.includes("EXTERNAL_AI_INPUT_HASH_MISMATCH"), "audited cloud input hash must be recomputed locally"],
  [caseService.includes("external_ai_draft_ids"), "historical doctor review responses must restore cloud draft references"],
  [caseService.includes("fuse_verified_evidence") && caseService.includes("fusion_summary_hash") && schemas.includes("class EvidenceFusionSummary"), "local fusion must be deterministic, integrity-bound, and part of the API contract"],
  [caseService.includes("OCR_DOCUMENT_OUTDATED") && store.includes("_require_latest_analyzed_ocr_document"), "new report generation must reject stale OCR confirmations in both service and storage layers"],
  [evidenceFusion.includes("当前图像模型能力仅覆盖疑似息肉和残渣/泡沫/遮挡") && evidenceFusion.includes("def _term_state") && evidenceFusion.includes('return "negative"') && evidenceFusion.includes('return "positive"'), "fusion logic must state model scope and distinguish positive from negated report concepts"],
  [!bridge.includes("localStorage") && !bridge.includes("sessionStorage"), "API key must not be persisted in browser storage"],
  [["CredWriteW", "CredReadW", "CredDeleteW", "CRED_TYPE_GENERIC"].every((symbol) => rust.includes(symbol)), "Windows Credential Manager must own optional persistent API keys"],
  [rust.includes("resolve_cloud_ai_api_key") && rust.includes("read_cloud_credential(provider, endpoint)"), "cloud requests must resolve endpoint-scoped saved credentials inside the Tauri process"],
  [rust.includes('cloud-ai/openai-compatible/{endpoint}') && rust.includes("validate_public_https_endpoint(endpoint)"), "custom-provider credentials must be bound to the validated HTTPS endpoint"],
  [bridge.includes("cloud_ai_credential_status") && bridge.includes("cloud_ai_credential_save") && bridge.includes("cloud_ai_credential_delete"), "frontend bridge must expose status, explicit save, and explicit delete only"],
  [!schemas.includes("api_key") && !store.includes("api_key"), "API keys must never enter local clinical schemas or SQLite"],
  [rust.includes("async fn cloud_ai_restore_draft") && rust.includes("validate_cloud_ai_draft_restore") && rust.includes("cache-lookup"), "restart recovery must query the exact audited local evidence cache"],
  [(() => { const start = rust.indexOf("async fn cloud_ai_restore_draft"); const end = rust.indexOf("async fn cloud_ai_assist_report"); return start >= 0 && end > start && !rust.slice(start, end).includes("request_cloud_ai("); })(), "draft recovery must remain local-only and never call an external provider"],
  [rust.includes("emit_cloud_ai_progress") && rust.includes('"checking_local_audit"') && rust.includes('"calling_cloud_service"') && rust.includes('"validating_response"') && rust.includes('"writing_local_audit"'), "cloud assistance must publish meaningful, ordered work stages"],
  [bridge.includes("restoreCloudAiDraft") && app.includes("restoreCloudAiDraft") && app.includes("cloudAiRestoreSequence"), "frontend must restore an exact local draft after restart without requiring an API call"],
  [app.includes('listen<CloudAiProgressEvent>("cloud-ai-progress"') && app.includes("cloudAiActiveRequestId.current"), "frontend progress must ignore stale cloud-assistance events"],
  [rust.includes("cloud_ai_service_identity") && rust.includes('"service_identity": service_identity') && schemas.includes("service_identity") && store.includes("service_identity"), "cloud cache and audit records must bind the validated service endpoint identity"],
];

const failed = checks.filter(([ok]) => !ok);
if (failed.length) {
  for (const [, message] of failed) console.error(`FAIL: ${message}`);
  process.exit(1);
}
console.log(`Cloud AI privacy and medical-boundary contract passed (${checks.length} checks).`);
