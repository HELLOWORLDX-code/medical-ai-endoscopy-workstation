# Component Specification

Use these shared responsibilities instead of page-specific copies.

| Component | Responsibility |
|---|---|
| `WorkstationShell` | Five-region composition, offline boundary, panel state |
| `TopContextBar` | Current exam context, local service/model/device status |
| `CaseSidebar` | Search, filters, compact case list, collapse |
| `CaseListItem` | Patient-safe identity, date, risk and workflow status |
| `MedicalViewer` | Correct aspect ratio, pan, zoom, fit, fullscreen |
| `ViewerToolbar` | Image tools with tooltip and keyboard access |
| `LesionOverlay` | Non-destructive AI boxes and focused finding state |
| `AnalysisPanel` | AI, review, case and report tabs |
| `LesionResultItem` | Class, confidence, risk, model provenance, locate action |
| `DoctorReviewPanel` | Separate doctor decision, evidence, revision and save state |
| `VideoTimeline` | Real timestamp/frame contract only; no simulated production behavior |
| `KeyframeStrip` | Real keyframes, selection and lesion markers |
| `StatusBadge` | Workflow state with text and restrained color |
| `RiskBadge` | Clinical review priority, never diagnosis |
| `ConfidenceIndicator` | Numeric confidence with accessible text |
| `ResizablePanel` | Bounded resize and collapse |
| `EmptyState` | One clear next action |
| `LoadingState` | Skeleton/progress without layout shift |
| `ErrorState` | Sanitized message, retry and log path action where allowed |
| `ConfirmDialog` | Destructive or irreversible confirmation |
| `Toast` | Short operation feedback, not clinical evidence |
| `ReportEditor` | Doctor-owned draft fields and format lock while generating |
| `ReportPreview` | Exact case/AI/review-bound artifact preview |

Every control needs a real handler, disabled reason, keyboard focus, and busy behavior. Preserve immutable AI raw fields and store doctor revisions separately.

