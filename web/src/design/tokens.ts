/**
 * Design tokens (§11). Single file for brand replacement.
 *
 * Direction: institutional, quiet, document-forward. The reference world is the
 * printed public record — bond paper, blue registry ink, rubber-stamped status
 * marks, hairline rules. Borrow its restraint, not its skeuomorphism.
 *
 * No LGU seal or official colour was supplied (DECISIONS 2026-08-04-19), so the
 * wordmark is text. If a seal appears, everything brand-related is here.
 */

export const colors = {
  ink: '#12213A',
  'ink-muted': '#5A6880',
  paper: '#FFFFFF',
  page: '#F1F3F7',
  rule: '#D6DCE6',
  registry: '#1B4F9C',
  'registry-tint': '#E8EFF9',
  'stamp-active': '#0F7B4F',
  'stamp-lapsed': '#B26B00',
  'stamp-void': '#A3262B',
} as const

/** One accent (`registry`). Status colours appear ONLY on status marks. */
export const statusColors = {
  active: 'stamp-active',
  superseded: 'stamp-lapsed',
  expired: 'stamp-lapsed',
  repealed: 'stamp-void',
  draft: 'ink-muted',
  unknown: 'ink-muted',
} as const

export type DocumentStatus = keyof typeof statusColors

export const fontFamily: Record<string, string[]> = {
  /** Document titles, answer headings, page titles ONLY. */
  display: ['"IBM Plex Serif"', 'Georgia', 'serif'],
  /** UI and body. */
  sans: ['"IBM Plex Sans"', 'system-ui', 'sans-serif'],
  /** Reference numbers, scores, dates in tables, ids, inspector JSON. */
  mono: ['"IBM Plex Mono"', 'ui-monospace', 'monospace'],
}

/** 12 / 13 / 14 / 16 / 20 / 26 / 34. Body is 14. */
export const fontSize: Record<string, [string, { lineHeight: string }]> = {
  xs: ['12px', { lineHeight: '1.35' }],
  sm: ['13px', { lineHeight: '1.45' }],
  base: ['14px', { lineHeight: '1.6' }],
  md: ['16px', { lineHeight: '1.6' }],
  lg: ['20px', { lineHeight: '1.4' }],
  xl: ['26px', { lineHeight: '1.3' }],
  '2xl': ['34px', { lineHeight: '1.2' }],
}

export const layout = {
  /** Radius 4px maximum. */
  radius: '4px',
  adminNavWidth: '240px',
  adminMaxWidth: '1440px',
  chatColumnWidth: '720px',
  provenanceRailWidth: '200px',
} as const

/** Almost none. Two exceptions, both honouring prefers-reduced-motion. */
export const motion = {
  rerankRowMs: 240,
  railHoverMs: 120,
} as const

export const wordmark = {
  text: 'Knowledge Base',
  hasSeal: false,
} as const
