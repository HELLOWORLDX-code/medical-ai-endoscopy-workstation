import type { Config } from "tailwindcss";

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "var(--canvas)",
        panel: "var(--panel)",
        "panel-muted": "var(--panel-muted)",
        "panel-float": "var(--panel-float)",
        line: "var(--line)",
        "line-strong": "var(--line-strong)",
        ink: "var(--ink)",
        muted: "var(--muted)",
        subtle: "var(--subtle)",
        action: "var(--action)",
        "on-action": "var(--on-action)",
        ai: "var(--ai)",
        "on-ai": "var(--on-ai)",
        confirmed: "var(--confirmed)",
        review: "var(--review)",
        "on-review": "var(--on-review)",
        viewer: "var(--viewer)",
        critical: "var(--critical)"
      },
      borderRadius: { workstation: "6px", dialog: "8px" },
      transitionProperty: { workstation: "color, background-color, border-color, opacity, transform, box-shadow" },
      transitionDuration: { workstation: "160ms" }
    }
  },
  plugins: []
} satisfies Config;
