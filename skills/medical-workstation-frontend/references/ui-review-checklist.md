# UI Review Checklist

## Product workflow

- [ ] One Windows application and one coherent workflow.
- [ ] Active case, media, AI state and doctor action are visible immediately.
- [ ] AI evidence is immutable and separated from doctor review.
- [ ] No fake button, fake chart, fake timeline, fake device or fake model status.
- [ ] Mandatory medical notice is persistently visible.

## Viewer and layout

- [ ] Viewer is the largest primary region.
- [ ] Images keep their aspect ratio at all supported sizes.
- [ ] Side panels resize/collapse within bounds.
- [ ] No page overflow, overlap, clipping or hidden primary action.
- [ ] Lesion selection focuses the real overlay or frame.

## States and safety

- [ ] Loading, empty, error, offline, disabled and cancelled states are distinguishable.
- [ ] Errors are concise and do not expose patient paths, tokens or tracebacks.
- [ ] Case switching cannot display a stale result or report.
- [ ] Report format is locked while generation is active.
- [ ] Downloaded report matches case, AI run, review revision, format and hash.

## Visual quality

- [ ] Tokens are used; feature files contain no arbitrary colors.
- [ ] No gradients, glass effects, glows, large radii or heavy shadows.
- [ ] Red is limited to high risk, serious error and destructive action.
- [ ] Icons come from Lucide and icon-only controls have tooltips.
- [ ] Typography is crisp at Windows 100%, 125%, 150% and 200% scaling.

## Evidence

- [ ] Real page opened successfully in a clean development environment.
- [ ] Screenshots captured at 1366x768, 1920x1080 and 2560x1440.
- [ ] Screenshot findings led to another iteration when needed.
- [ ] Independent reviewer findings are resolved or recorded with evidence.

