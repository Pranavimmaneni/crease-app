// Vercel function: every /api/* request goes to the Render API through here (vercel.json rewrite), with the origin
// secret added (deploy 9 Dec 2026; closes the forged-IP finding). The API trusts x-real-ip only when x-origin-secret
// matches ORIGIN_SECRET (api/app/accounts.py ip_from). A value that the client sent for x-origin-secret is dropped;
// x-real-ip is the address that Vercel itself put on the request.
//
// Vercel settings (Project > Settings > Environment Variables, Production):
//   CREASE_API_ORIGIN   https address of the Render API, no path (for example https://crease-api-9xrw.onrender.com)
//   ORIGIN_SECRET       the same value as ORIGIN_SECRET on Render (secret)
// The answer streams through (Ask and plan runs send NDJSON for up to 150 s; maxDuration in vercel.json).

const DROP_REQUEST = new Set(['host', 'connection', 'content-length', 'x-origin-secret', 'x-real-ip', 'x-forwarded-for',
  'x-forwarded-host', 'x-forwarded-proto', 'accept-encoding', 'forwarded'])
const DROP_RESPONSE = new Set(['content-encoding', 'content-length', 'transfer-encoding', 'connection', 'set-cookie'])

async function proxy(request) {
  const origin = (process.env.CREASE_API_ORIGIN || '').replace(/\/+$/, '')
  const secret = process.env.ORIGIN_SECRET || ''
  if (!origin.startsWith('https://') || !secret) {
    return new Response(JSON.stringify({ detail: 'The API address is not set.' }), {
      status: 503, headers: { 'content-type': 'application/json' } })
  }
  const url = new URL(request.url)
  // The rewrite gives the original path in ?p= (vercel.json); the other query parameters stay as they were.
  const path = url.searchParams.get('p') || ''
  url.searchParams.delete('p')
  if (path.split('/').some((s) => s === '..')) {
    return new Response(JSON.stringify({ detail: 'Bad path.' }), { status: 400, headers: { 'content-type': 'application/json' } })
  }
  const target = `${origin}/api/${path}${url.search}`

  const headers = new Headers()
  request.headers.forEach((value, name) => {
    if (!DROP_REQUEST.has(name.toLowerCase())) headers.set(name, value)
  })
  headers.set('x-origin-secret', secret)
  const ip = request.headers.get('x-real-ip')
  if (ip) headers.set('x-real-ip', ip)
  headers.set('accept-encoding', 'identity')  // no compression, so a stream is not held back

  const hasBody = !['GET', 'HEAD'].includes(request.method)
  const upstream = await fetch(target, {
    method: request.method, headers, body: hasBody ? request.body : undefined, redirect: 'manual',
    ...(hasBody ? { duplex: 'half' } : {}),
  })
  const out = new Headers()
  upstream.headers.forEach((value, name) => {
    if (!DROP_RESPONSE.has(name.toLowerCase())) out.set(name, value)
  })
  for (const cookie of upstream.headers.getSetCookie()) out.append('set-cookie', cookie)
  return new Response(upstream.body, { status: upstream.status, statusText: upstream.statusText, headers: out })
}

export const GET = proxy
export const POST = proxy
export const PUT = proxy
export const PATCH = proxy
export const DELETE = proxy
export const OPTIONS = proxy
export const HEAD = proxy
