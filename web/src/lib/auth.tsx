// Who is signed in, and their quota (F8). One copy for the whole app; pages call refresh() after Ask.
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { getFresh, postJson, type Me } from './api'

interface Auth extends Me {
  ready: boolean
  refresh: () => Promise<void>
  signIn: (email: string, password: string) => Promise<void>
  signUp: (email: string, password: string, inviteCode: string) => Promise<void>
  signOut: () => Promise<void>
}

const GUEST: Me = { user: null, quota: null }
const AuthContext = createContext<Auth | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me>(GUEST)
  const [ready, setReady] = useState(false)
  // Bumped by sign-in, sign-up and sign-out. A /me reply that started before one of them is stale.
  const version = useRef(0)
  const refresh = useCallback(async () => {
    const started = version.current
    try {
      const next = await getFresh<Me>('/api/auth/me') // a guest gets { user: null }
      if (version.current === started) setMe(next)
    } catch {
      // A network failure is not a sign-out: keep what we know.
    }
    setReady(true)
  }, [])
  const change = useCallback(async (path: string, body?: unknown) => {
    version.current += 1
    setMe(await postJson<Me>(path, body))
  }, [])
  useEffect(() => {
    refresh()
  }, [refresh])
  const signIn = useCallback((email: string, password: string) => change('/api/auth/signin', { email, password }), [change])
  const signUp = useCallback(
    (email: string, password: string, inviteCode: string) =>
      change('/api/auth/signup', { email, password, invite_code: inviteCode }),
    [change],
  )
  const signOut = useCallback(() => change('/api/auth/signout'), [change])
  return (
    <AuthContext.Provider value={{ ...me, ready, refresh, signIn, signUp, signOut }}>{children}</AuthContext.Provider>
  )
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth needs AuthProvider')
  return auth
}
