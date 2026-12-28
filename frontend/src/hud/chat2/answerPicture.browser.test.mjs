// The picture an answer makes, on the real chat screen in Chrome, on a computer and a phone: a quiet field of its shape at once,
// the picture in the very same place, a press opens it large, and Save and Share hand over the stored file.
import assert from 'node:assert/strict'
import test from 'node:test'
import { join } from 'node:path'
import { readFile } from 'node:fs/promises'
import { ev, received } from './eventFakes.mjs'
import { browserSession } from './exchangeBrowser.mjs'

const SIZES = [{ width: 1366, height: 768 }, { width: 1920, height: 1080 }, { width: 390, height: 844, phone: true }]
const shots = process.env.KALMEX_CARD_SHOTS
const SHAPES = { wide: { width: 1536, height: 1024 }, tall: { width: 1024, height: 1536 }, square: { width: 1024, height: 1024 } }
const ABOUT = 'A floor plan of a small bakery with the oven on the left'
const doing = (tools, picture) => ({ type: 'doing', request_id: 'q1', tools, ...(picture ? { picture } : {}) })
const done = (picture, text = 'Here is the plan.') => ev(2, 'answer.committed', 'q1', { kind: 'answer', text, text_chars: text.length, written_by: 'conversation',
  notes: picture ? [{ key: 'picture', id: 'p1', name: 'Bakery plan.png', about: ABOUT, ...picture }] : [], links: [], outputs: [] })
const push = (page, ...frames) => page.evaluate(all => window.__pushChatFrames(all), frames)

/** The picture's place in its answer, the words drawn beside it, and whether the picture is there. */
const look = page => page.evaluate(() => {
  const row = document.querySelector('[data-testid="chat2-request"]'), pic = row.querySelector('[data-testid="chat-made-picture"]')
  const o = row.getBoundingClientRect(), r = pic?.getBoundingClientRect(), text = row.querySelector('[data-testid="chat2-answer-text"]')?.getBoundingClientRect()
  return { box: r && [r.x - o.x, r.y - o.y, r.width, r.height].map(Math.round), there: !!pic?.hasAttribute('data-there'), below: text ? Math.round(text.top - r?.bottom) : null,
    body: row.querySelector('.k-exchange__body').getBoundingClientRect().width, line: !!row.querySelector('[data-testid="chat2-doing"], [data-testid="chat2-waiting"]') }
})

test('its field stands at once, the picture takes its place, and nothing moves', async () => {
  const problems = []
  for (const size of SIZES) {
    for await (const { page, show } of browserSession(size, problems)) {
      for (const [name, shape] of Object.entries(SHAPES)) {
        await show({ frames: [received(1, 'q1', 'create a pic of a plan')], setup: { liveFrames: true }, mark: { testid: 'chat2-request' } }, size)
        await push(page, doing(['create_picture'], shape))
        await page.getByTestId('chat-made-picture').waitFor()
        const field = await look(page)
        assert.equal(field.there, false)
        assert.equal(field.line, false, 'no line of words beside the quiet field')
        assert.ok(Math.abs(field.box[2] / field.box[3] - shape.width / shape.height) < 0.02, `${name}: ${field.box}`)
        assert.ok(field.box[2] <= field.body + 1 && field.box[3] <= size.height * 0.65, `${name} at ${size.width}: ${field.box}`)
        assert.ok(await page.getByTestId('chat2-stop').isVisible(), 'it can be stopped')
        if (shots) await page.screenshot({ path: join(shots, `field-${name}-${size.width}.png`) })
        await push(page, doing([], { ...shape, id: 'p1', about: ABOUT }))
        await page.locator('[data-testid="chat-made-picture"][data-there]').waitFor()
        assert.deepEqual((await look(page)).box, field.box, `${name}: the picture came`)
        await push(page, done(shape))
        await page.getByTestId('chat2-answer-text').waitFor()
        const end = await look(page)
        assert.deepEqual([end.box, end.there], [field.box, true], `${name}: the answer came`)
        assert.ok(end.below >= 0, 'the words stand under it')
      }
    }
  }
  assert.deepEqual(problems, [])
})

test('the person writes on while it is made, and its field stays without words', async () => {
  const problems = []
  for await (const { page, show } of browserSession(SIZES[2], problems)) {
    await show({ frames: [received(1, 'q1', 'create a pic of a plan')], setup: { liveFrames: true }, mark: { testid: 'chat2-request' } }, SIZES[2])
    await push(page, doing(['create_picture'], SHAPES.wide), received(2, 'q2', 'and what day is it?'))
    await page.locator('[data-testid="chat2-request"][data-request-id="q2"]').waitFor()
    const words = await page.locator('[data-testid="chat2-request"][data-request-id="q1"] .k-exchange__body').innerText()
    assert.equal(words.replace('Making the picture...', '').trim(), '', 'the one line is for a screen reader')
    // Stop stands at the end of the line under the person's words, as for all work that runs behind a newer message
    assert.equal(await page.locator('[data-testid="chat2-request"][data-request-id="q1"]').getByRole('button', { name: /^Stop/ }).count(), 1)
  }
  assert.deepEqual(problems, [])
})

test('one that did not come leaves its words and no field', async () => {
  const problems = []
  for await (const { page, show } of browserSession(SIZES[0], problems)) {
    await show({ frames: [received(1, 'q1', 'create a pic of a plan')], setup: { liveFrames: true }, mark: { testid: 'chat2-request' } }, SIZES[0])
    await push(page, doing(['create_picture'], SHAPES.wide))
    await page.getByTestId('chat-made-picture').waitFor()
    await push(page, doing([]))
    await page.getByTestId('chat-made-picture').waitFor({ state: 'detached' })
    await push(page, done(null, 'OpenAI does not make this picture.'))
    await page.getByTestId('chat2-answer-text').waitFor()
    assert.equal(await page.getByTestId('chat-made-picture').count(), 0)
    assert.equal(await page.getByTestId('chat-picture-save').count(), 0)
  }
  assert.deepEqual(problems, [])
})

test('a press opens it large, Save gives the stored file its name, Share hands the file over or copies it', async () => {
  const problems = []
  for (const size of [SIZES[0], SIZES[2]]) {
    for await (const { page, show } of browserSession(size, problems)) {
      await show({ frames: [received(1, 'q1', 'create a pic of a plan'), done(SHAPES.wide)], setup: {}, mark: { testid: 'chat-made-picture' } }, size)
      const picture = page.getByRole('img', { name: ABOUT })
      await page.locator('[data-testid="chat-made-picture"][data-there]').waitFor()
      assert.equal(await picture.count(), 1, 'a screen reader hears what it shows')
      assert.ok(!(await page.getByTestId('chat2-request').innerText()).includes(ABOUT), 'and nobody else reads it')
      await page.getByRole('button', { name: 'Open the picture large' }).click()
      await page.getByTestId('chat-picture-large').getByText('Bakery plan', { exact: true }).waitFor()
      if (shots) await page.screenshot({ path: join(shots, `large-${size.width}.png`) })
      await page.keyboard.press('Escape')
      await page.getByTestId('chat-picture-large').waitFor({ state: 'detached' })

      const [file] = await Promise.all([page.waitForEvent('download'), page.getByTestId('chat-picture-save').click()])
      assert.equal(file.suggestedFilename(), 'Bakery plan.png')
      assert.deepEqual([...(await readFile(await file.path())).subarray(1, 4)], [...Buffer.from('PNG')])

      await page.evaluate(() => {
        navigator.canShare = data => !!data.files
        navigator.share = async data => { window.__shared = data.files.map(f => [f.name, f.type, f.size > 0]) }
      })
      await page.getByTestId('chat-picture-share').click()
      await page.waitForFunction(() => window.__shared)
      assert.deepEqual(await page.evaluate(() => window.__shared), [['Bakery plan.png', 'image/png', true]])
      await page.evaluate(() => {
        navigator.canShare = undefined
        Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { write: async items => { window.__copied = items[0].types } } })
      })
      await page.locator('[data-testid="chat-picture-share"]:not(.is-pressed)').click()      // the kit takes a second press only after the first one
      await page.waitForFunction(() => window.__copied)
      assert.deepEqual(await page.evaluate(() => window.__copied), ['image/png'])
      await page.getByText('Picture copied').first().waitFor()
    }
  }
  assert.deepEqual(problems, [])
})
