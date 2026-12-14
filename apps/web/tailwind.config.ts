import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: ["class", '[data-theme="dark"]'],
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "DM Sans",
          "-apple-system",
          "BlinkMacSystemFont",
          "Segoe UI",
          "Roboto",
          "Helvetica Neue",
          "Arial",
          "sans-serif",
        ],
        mono: [
          "JetBrains Mono",
          "Fira Code",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Monaco",
          "Consolas",
          "monospace",
        ],
      },
      colors: {
        brand: {
          DEFAULT: "#288dff",
          hover: "#2563eb",
          navy: "#0d2a4c",
          emerald: "#1fc16b",
          crimson: "#ff2056",
        },
        surface: {
          canvas: "var(--bg-canvas)",
          panel: "var(--bg-panel)",
          elevated: "var(--bg-elevated)",
          subtle: "var(--bg-subtle)",
        },
        ink: {
          primary: "var(--text-primary)",
          secondary: "var(--text-secondary)",
          muted: "var(--text-muted)",
        },
        line: {
          DEFAULT: "var(--border-color)",
          strong: "var(--border-strong)",
        },
      },
      boxShadow: {
        soft: "0 1px 2px rgba(13, 42, 76, 0.04), 0 4px 12px rgba(13, 42, 76, 0.04)",
        panel: "0 1px 3px rgba(13, 42, 76, 0.05), 0 8px 24px rgba(13, 42, 76, 0.06)",
      },
    },
  },
  plugins: [],
};

export default config;
