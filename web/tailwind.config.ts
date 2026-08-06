import type { Config } from 'tailwindcss'
import typography from '@tailwindcss/typography'
import { colors, fontFamily, fontSize, layout } from './src/design/tokens'

/** Tailwind v3.4 deliberately, not v4 — stable plugin behaviour (§2.2). */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors,
      fontFamily,
      fontSize,
      borderRadius: { DEFAULT: layout.radius, sm: '2px', md: layout.radius },
      maxWidth: {
        chat: layout.chatColumnWidth,
        admin: layout.adminMaxWidth,
      },
      spacing: {
        nav: layout.adminNavWidth,
        rail: layout.provenanceRailWidth,
      },
      boxShadow: {
        // Shadows only on overlays, never on cards (§11.3).
        overlay: '0 8px 24px rgba(18, 33, 58, 0.12)',
        none: 'none',
      },
    },
  },
  plugins: [typography],
} satisfies Config
