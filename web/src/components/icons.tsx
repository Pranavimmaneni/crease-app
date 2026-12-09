// Line icons for the nav (24 x 24, 1.8 px stroke). Decorative: the link next to each icon has the text.
import type { ReactNode } from 'react'

function Svg({ children, size = 22 }: { children: ReactNode; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  )
}

export const ICONS = {
  home: <Svg><path d="M4 11l8-6.5 8 6.5v8.5a1 1 0 0 1-1 1h-4.5v-6h-5v6H5a1 1 0 0 1-1-1z" /></Svg>,
  ask: <Svg><path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-8l-4.5 3.5V16H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z" /></Svg>,
  players: <Svg><circle cx="12" cy="8" r="3.6" /><path d="M4.5 20c.8-4 3.6-5.8 7.5-5.8s6.7 1.8 7.5 5.8" /></Svg>,
  matchups: <Svg><path d="M4 8h13l-3-3M20 16H7l3 3" /></Svg>,
  venues: <Svg><path d="M12 21s7-6.2 7-11.5a7 7 0 1 0-14 0C5 14.8 12 21 12 21z" /><circle cx="12" cy="9.5" r="2.5" /></Svg>,
  auction: <Svg><path d="M13.5 4.5l6 6-2.8 2.8-6-6zM10.7 7.3l-6.2 6.2 2.8 2.8 6.2-6.2M4 20h9" /></Svg>,
  fantasy: <Svg><path d="M12 4l2.4 4.9 5.4.8-3.9 3.8.9 5.4-4.8-2.5-4.8 2.5.9-5.4-3.9-3.8 5.4-.8z" /></Svg>,
  plan: <Svg><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M4 10h16M10 10v10" /></Svg>,
  fixtures: <Svg><rect x="4" y="5.5" width="16" height="14.5" rx="2.5" /><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4" /></Svg>,
  more: <Svg><circle cx="5.5" cy="12" r="1.3" /><circle cx="12" cy="12" r="1.3" /><circle cx="18.5" cy="12" r="1.3" /></Svg>,
  search: <Svg size={20}><circle cx="10.5" cy="10.5" r="6.5" /><path d="M15.5 15.5 21 21" /></Svg>,
  chevron: <Svg size={18}><path d="M9 6l6 6-6 6" /></Svg>,
} as const

export type IconName = keyof typeof ICONS
