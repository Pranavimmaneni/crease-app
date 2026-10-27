// Draw the Crease app icons (PWA, iPhone home screen, favicon) and save them as PNGs in public/.
// Run from web/: node scripts/make-icons.mjs
// The look follows docs/design.md: ink background, the skewed volt stripe, a white italic display "C".
import { chromium } from '@playwright/test'

const ICONS = [
  { file: 'pwa-512.png', size: 512, maskable: false },
  { file: 'pwa-192.png', size: 192, maskable: false },
  { file: 'maskable-512.png', size: 512, maskable: true }, // Android crops to a circle: keep the C in the middle 80%
  { file: 'apple-touch-icon.png', size: 180, maskable: true }, // iPhone rounds the corners itself
  { file: 'favicon-32.png', size: 32, maskable: false },
]

function page(size, maskable) {
  const scale = maskable ? 0.78 : 1
  return `<!doctype html><html><head>
<link href="https://fonts.googleapis.com/css2?family=Archivo:ital,wdth,wght@1,62,900&display=block" rel="stylesheet">
<style>
  html, body { margin: 0; width: ${size}px; height: ${size}px; overflow: hidden; background: #0b0d12; }
  .box { position: relative; width: 100%; height: 100%; }
  .stripe { position: absolute; top: -10%; height: 120%; width: ${size * 0.2 * scale}px; left: ${size * (0.5 + 0.2 * scale)}px;
            background: #d4ff3a; transform: skewX(-14deg); }
  .c { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
       padding-right: ${size * 0.1 * scale}px;
       font-family: Archivo; font-style: italic; font-weight: 900; font-stretch: 62%;
       font-size: ${size * 0.92 * scale}px; line-height: 1; color: #f4f5f7; }
</style></head>
<body><div class="box"><div class="stripe"></div><div class="c">C</div></div></body></html>`
}

const browser = await chromium.launch()
for (const icon of ICONS) {
  const tab = await browser.newPage({ viewport: { width: icon.size, height: icon.size } })
  await tab.setContent(page(icon.size, icon.maskable))
  await tab.evaluate(() => document.fonts.ready)
  await tab.screenshot({ path: `public/${icon.file}` })
  await tab.close()
  console.log(`public/${icon.file}`)
}
await browser.close()
