# Layout Specification

## Five regions

1. Top context bar: 48-56px. Show product, current patient/exam, model, device, service, and doctor status.
2. Case sidebar: 260-300px, resizable and collapsible. Compact search, status filters, and case rows.
3. Medical viewer: `data-workstation-region="viewer"`; largest region, black-gray canvas, preserved media aspect ratio.
4. Analysis panel: 340-400px, resizable and collapsible. Tabs for AI findings, doctor review, case information, and report draft.
5. Timeline: 104-144px only when video context exists. Image mode uses a compact media strip, not a fake video timeline.

## Responsive constraints

| Viewport | Behavior |
|---|---|
| 2560x1440 | Full five-region layout; viewer receives surplus width |
| 1920x1080 | Full layout with compact metadata |
| 1366x768 | Side panels use minimum widths; low-frequency labels collapse before viewer shrinks |

- Never distort medical media.
- No horizontal page scroll at supported sizes.
- Panels may scroll internally, but top context and current image remain stable.
- At 125-200% Windows scaling, preserve reachable primary actions and allow panel collapse.
- Dialogs use `max-height` and internal scrolling; they cannot exceed the viewport.

## Interaction invariants

- Selecting a case invalidates stale async results from the previous case.
- Resizing cannot reduce the viewer below a clinically useful minimum.
- Fullscreen mode keeps the safety notice and access to AI overlay controls.
- Selecting a lesion focuses its actual box/frame; do not show a success toast without navigation.
- AI and doctor result areas remain visually and structurally distinct.

