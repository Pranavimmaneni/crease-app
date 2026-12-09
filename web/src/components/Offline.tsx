// Offline state (F11). The service worker keeps the app and the stat pages you opened; Ask and accounts need a connection.
import { useEffect, useState } from 'react'

export function useOnline(): boolean {
  const [online, setOnline] = useState(() => (typeof navigator === 'undefined' ? true : navigator.onLine))
  useEffect(() => {
    const up = () => setOnline(true)
    const down = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', down)
    return () => {
      window.removeEventListener('online', up)
      window.removeEventListener('offline', down)
    }
  }, [])
  return online
}

export function OfflineBanner() {
  const online = useOnline()
  if (online) return null
  return (
    <div role="status" className="border-b border-line bg-soft px-4 py-2 text-center text-[13px] font-semibold text-warn">
      You're offline. Pages you opened before still work. Ask and sign-in need a connection.
    </div>
  )
}
