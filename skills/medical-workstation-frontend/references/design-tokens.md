# Design Tokens

Define tokens once in Tailwind and CSS variables. Feature components consume semantic names, never raw hex values.

## Color

| Token | Value | Use |
|---|---:|---|
| `canvas` | `#0B0D10` | Window and viewer surroundings |
| `panel` | `#11151A` | Primary panel |
| `panel-secondary` | `#161B22` | Nested functional area |
| `panel-float` | `#1B2129` | Menus and floating tools |
| `line` | `rgba(255,255,255,0.08)` | Default boundary |
| `line-strong` | `rgba(255,255,255,0.14)` | Selected or resizable boundary |
| `ink` | `#F1F5F9` | Primary text |
| `muted` | `#94A3B8` | Secondary text |
| `subtle` | `#64748B` | Metadata |
| `accent` | `#3B82F6` | Normal action |
| `ai` | `#22B8CF` | AI evidence |
| `confirmed` | `#22C55E` | Doctor-confirmed result |
| `review` | `#F59E0B` | Pending review |
| `danger` | `#EF4444` | High risk, error, destructive action only |

## Geometry

- Base spacing: 4px; common gaps: 8, 12, 16, 20px.
- Regular radius: 6px; compact controls: 4px; dialogs: at most 10px.
- Border: 1px. Use a stronger border for focus and selection.
- Shadows: only menus/dialogs; low-opacity and short spread.
- Control height: 32-36px compact, 40px for the primary workflow action.
- Icon size: 14-18px. Icon-only controls require a tooltip and accessible name.

## Typography

- Windows-first stack: `Inter`, `Microsoft YaHei UI`, `Microsoft YaHei`, sans-serif.
- Body: 13-14px; metadata: 11-12px; panel heading: 14-16px; top context title: at most 18px.
- Line height: 1.35 for controls, 1.5 for report text.
- Letter spacing: 0.

## Motion and layers

- Duration: 120-200ms; opacity, color, and short expand/collapse only.
- Respect `prefers-reduced-motion`.
- Layers: viewer 0, overlay 10, floating toolbar 20, popover 40, dialog 60, toast 80.

