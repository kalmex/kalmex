const { chromium } = require('../../frontend/node_modules/@playwright/test')
const fs = require('node:fs')

async function run() {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'))
  const executablePath = [process.env.KALMEX_BROWSER, '/usr/bin/google-chrome', '/usr/bin/chromium',
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].filter(Boolean).find(fs.existsSync)
  const browser = await chromium.launch({ executablePath })
  try {
    const page = await browser.newPage()
    await page.route(input.origin + '/', route => route.fulfill({ contentType: 'text/html', body: '<main></main>' }))
    await page.goto(input.origin)
    await page.evaluate(async ({ owner, stranger, image }) => {
      const jpeg = Uint8Array.from(atob(image), c => c.charCodeAt(0))
      const call = async (method, status, body, headers = owner) => {
        const response = await fetch('/profile/picture', { method, headers, body })
        if (response.status !== status) throw Error(method + ' got ' + response.status + ' expected ' + status)
        if (status === 200) return (await response.json()).picture
      }
      await call('PUT', 422, new File(['fake'], 'valid.jpg', { type: 'image/jpeg' }))
      await call('PUT', 413, new Blob([jpeg, new Uint8Array(2097152)]))
      await call('PUT', 200, new File([jpeg], 'photo.jpg'))
      const saved = await call('GET', 200)
      if (atob(saved.split(',')[1]).includes('Exif')) throw Error('location metadata retained')
      const picture = new Image()
      picture.src = saved
      await picture.decode()
      if (picture.width !== 128 || picture.height !== 128) throw Error('wrong dimensions')
      await call('GET', 403, undefined, stranger)
    }, input)
    await page.route(input.rest + '/', route => route.fulfill({ contentType: 'text/html', body: '<main></main>' }))
    await page.goto(input.rest)
    await page.evaluate(async ({ direct }) => {
      const response = await fetch('/rest/v1/kalmex_profile_pictures', { headers: direct })
      if (!response.ok || (await response.json()).length !== 0) throw Error('picture bucket exposed')
    }, input)
    await page.goto(input.origin)
    await page.evaluate(async ({ owner }) => {
      const call = async method => {
        const response = await fetch('/profile/picture', { method, headers: owner })
        if (!response.ok) throw Error(method + ' failed')
        return (await response.json()).picture
      }
      await call('DELETE')
      if (await call('GET') !== null) throw Error('picture survived deletion')
    }, input)
  } finally {
    await browser.close()
  }
}

run().catch(error => { console.error(error); process.exitCode = 1 })
