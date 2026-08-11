import type { Config } from 'tailwindcss'
import typography from '@tailwindcss/typography'
import { colors, fontFamily, fontSize, layout, motion } from './src/design/tokens'

/** Tailwind v3.4 deliberately, not v4 — stable plugin behaviour (§2.2). */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors,
      fontFamily,
      fontSize,
      borderRadius: {
        DEFAULT: layout.radius,
        sm: layout.radiusSm,
        md: layout.radius,
        lg: '16px',
      },
      maxWidth: {
        chat: layout.chatColumnWidth,
        admin: layout.adminMaxWidth,
      },
      spacing: {
        nav: layout.adminNavWidth,
        'source-panel': layout.sourcePanelWidth,
      },
      boxShadow: {
        // Soft and low-contrast. A card should read as lifted off the page,
        // not as a box with a drop shadow (DECISIONS 2026-08-07-01).
        card: '0 1px 2px rgba(17, 24, 39, 0.04), 0 2px 8px rgba(17, 24, 39, 0.04)',
        'card-hover': '0 1px 2px rgba(17, 24, 39, 0.05), 0 4px 16px rgba(17, 24, 39, 0.07)',
        tooltip: '0 4px 16px rgba(17, 24, 39, 0.12)',
        overlay: '0 8px 32px rgba(17, 24, 39, 0.14)',
        none: 'none',
      },
      transitionDuration: {
        fast: `${motion.fastMs}ms`,
        DEFAULT: `${motion.baseMs}ms`,
        panel: `${motion.panelMs}ms`,
      },
      keyframes: {
        'fade-in': {
          '0%': { opacity: '0', transform: 'translateY(2px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        'pulse-soft': {
          '0%, 100%': { opacity: '0.35' },
          '50%': { opacity: '1' },
        },
      },
      animation: {
        'fade-in': `fade-in ${motion.baseMs}ms ease-out`,
        'pulse-soft': 'pulse-soft 1.4s ease-in-out infinite',
      },
    },
  },
  plugins: [typography],
} satisfies Config
