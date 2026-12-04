---
name: medical-workstation-frontend
description: Design, implement, and visually audit this project's React, TypeScript, Tailwind, shadcn/ui, and Tauri medical AI workstation frontend. Use for workstation layout, viewer, case list, AI findings, doctor review, report UI, responsive behavior, accessibility, and Playwright screenshot iteration. Do not use PyQt Widgets as the primary visual layer or rewrite preserved Python AI logic.
---

# Medical Workstation Frontend

Build one mature Windows medical AI workstation. Preserve the existing PyQt release and Python business modules until the Tauri version passes independent acceptance.

## Required workflow

1. Inspect the current components, tokens, screenshots, and business contracts before editing.
2. Pick one bounded visual group per iteration, such as viewer toolbar or review panel.
3. Reuse existing components and tokens. Add a shared component only when ownership is clear.
4. Keep AI evidence immutable and separate from the doctor's final review.
5. Implement loading, empty, error, offline, disabled, cancellation, and success states for changed flows.
6. Start the real React/Tauri surface in a clean development environment.
7. Run `scripts/ui_audit.js` and inspect screenshots at 1366x768, 1920x1080, and 2560x1440.
8. Compare screenshots with the workstation criteria and iterate. A successful build is not visual acceptance.
9. Ask an independent reviewer to judge the finished group against requirements.

## Non-negotiable rules

- Use React, TypeScript, Vite, Tailwind CSS, shadcn/ui, Lucide React, TanStack Table, and Apache ECharts where their capabilities are actually needed.
- Package the visual layer with Tauri 2. Do not require a browser window or address bar.
- Do not make PyQt5/PyQt6 Widgets, Qt Designer, or QSS the primary interface.
- Keep the central medical image viewer as the largest and strongest visual region.
- Follow compact Linear-like density, restrained Vercel-like hierarchy, and a Figma-like central workspace without copying a brand.
- Never hardcode colors in feature components; use design tokens.
- Do not use Emoji as icons, broad gradients, glass effects, colored glow, oversized radii, heavy shadows, decorative dashboards, fake charts, or nonfunctional controls.
- Never send patient media to a network model by default.
- Never present AI output as a diagnosis. Always display: `AI结果仅供医生复核参考，不作为独立诊断结论。`
- Do not modify model weights or rewrite V24, OCR, rules, storage, or report algorithms while doing frontend work.

## Load references as needed

- Tokens and motion: [references/design-tokens.md](references/design-tokens.md)
- Five-region layout and scaling: [references/layout-spec.md](references/layout-spec.md)
- Shared component responsibilities: [references/component-spec.md](references/component-spec.md)
- Visual direction and anti-patterns: [references/visual-references.md](references/visual-references.md)
- Final screenshot review: [references/ui-review-checklist.md](references/ui-review-checklist.md)

Run the audit from the skill directory:

```powershell
node scripts/ui_audit.js --url http://127.0.0.1:1420 --out assets/reference-screenshots
```

