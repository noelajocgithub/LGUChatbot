/**
 * Design tokens (§11, revised 2026-08-07). Single file for brand replacement.
 *
 * **Direction changed at the operator's request.** §11 originally specified an
 * institutional, document-forward look — bond paper, registry ink, rubber-
 * stamped status marks, hairline rules, no shadows on cards. The operator asked
 * for the calm, elevated aesthetic of a contemporary AI assistant instead:
 * one sans typeface, a flat type scale, generous leading, soft-shadowed cards
 * and pill badges. Recorded in DECISIONS.md 2026-08-07-01.
 *
 * What survived the change, because it is product substance rather than style:
 * status still has its own colour, a lapsed source is still visibly lapsed, and
 * monospace is still reserved for identifiers.
 *
 * No LGU seal or official colour was supplied (DECISIONS 2026-08-04-19), so the
 * wordmark is text. If a seal appears, everything brand-related is here.
 */

export const colors = {
  ink: '#111827',
  'ink-muted': '#6B7280',
  'ink-subtle': '#9CA3AF',
  paper: '#FFFFFF',
  page: '#F7F8FA',
  rule: '#E7E9EE',
  'rule-strong': '#D6DAE3',

  /** The single accent. Used for the user bubble, links and active states. */
  registry: '#3730A3',
  'registry-hover': '#312E81',
  'registry-tint': '#EEF0FB',

  /** Status. Each is a pill: `-bg` behind `-fg` text. */
  'stamp-active': '#166534',
  'stamp-active-bg': '#DCFCE7',
  'stamp-lapsed': '#92400E',
  'stamp-lapsed-bg': '#FEF3C7',
  'stamp-void': '#991B1B',
  'stamp-void-bg': '#FEE2E2',
} as const

/** One accent (`registry`). Status colours appear ONLY on status pills. */
export const statusColors = {
  active: 'stamp-active',
  superseded: 'stamp-lapsed',
  expired: 'stamp-lapsed',
  repealed: 'stamp-void',
  draft: 'ink-muted',
  unknown: 'ink-muted',
} as const

export type DocumentStatus = keyof typeof statusColors

/**
 * One typeface everywhere. The serif display face is gone: a title set in a
 * different family *and* a much larger size read as a marketing page, and the
 * operator asked for a uniform hierarchy carried by weight rather than size.
 */
export const fontFamily: Record<string, string[]> = {
  sans: ['Inter', 'system-ui', '-apple-system', 'sans-serif'],
  /** Kept for titles so existing markup keeps working — same family now. */
  display: ['Inter', 'system-ui', '-apple-system', 'sans-serif'],
  /** Reference numbers, source IDs, dates, inspector JSON. Identifiers only. */
  mono: ['"IBM Plex Mono"', 'ui-monospace', 'monospace'],
}

/**
 * A deliberately *flat* scale: 12 / 13 / 15 / 16 / 18 / 20 / 24.
 *
 * The previous scale ran to 34px and jumped 26 → 34 between levels, so a page
 * title dwarfed the answer beneath it. Hierarchy now comes from weight and
 * spacing. Leading is generous throughout — body at 1.7 is the single biggest
 * contributor to an uncrowded feel.
 */
export const fontSize: Record<string, [string, { lineHeight: string }]> = {
  xs: ['12px', { lineHeight: '1.5' }],
  sm: ['13px', { lineHeight: '1.6' }],
  base: ['15px', { lineHeight: '1.7' }],
  md: ['16px', { lineHeight: '1.7' }],
  lg: ['18px', { lineHeight: '1.55' }],
  xl: ['20px', { lineHeight: '1.45' }],
  '2xl': ['24px', { lineHeight: '1.35' }],
}

export const layout = {
  /** Cards and bubbles. Pills use `rounded-full` directly. */
  radius: '12px',
  radiusSm: '8px',
  adminNavWidth: '240px',
  adminMaxWidth: '1440px',
  chatColumnWidth: '760px',
  /** The "Referenced Ordinances & Sources" panel. */
  sourcePanelWidth: '380px',
} as const

/**
 * Short and consistent. Every transition below respects
 * `prefers-reduced-motion` via the global rule in `index.css`.
 */
export const motion = {
  fastMs: 120,
  baseMs: 180,
  panelMs: 240,
} as const

export const wordmark = {
  text: 'Knowledge Base',
  hasSeal: false,
} as const
