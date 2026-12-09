// Start time: the ground time from the fixture list, the same moment in your time, in IST and in Melbourne time.

function at(utc: string, timeZone: string | undefined, locale: string): string {
  return new Date(utc).toLocaleString(locale, {
    timeZone,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  })
}

export interface StartLine {
  label: string
  text: string
}

export function startLines(start: { ground_time: string | null; ground_tz: string | null; utc: string | null }, matchDate: string): StartLine[] {
  if (!start.utc) {
    return [{ label: 'Ground time', text: start.ground_time ? `${matchDate}, ${start.ground_time}` : 'Start time not known' }]
  }
  return [
    // The browser's own locale: 'EST' in New York, not 'GMT-5' (user review 9 Dec)
    { label: 'Your time', text: at(start.utc, undefined, navigator.language || 'en-GB') },
    { label: 'India (IST)', text: at(start.utc, 'Asia/Kolkata', 'en-IN') },
    { label: 'Melbourne', text: at(start.utc, 'Australia/Melbourne', 'en-AU') },
  ]
}
