// The pictures of the chat: what the browser does before a picture leaves (a JPEG, PNG or WebP no longer than
// 1568 pixels on its longest side, turned upright, no metadata: the canvas writes none), and the three calls the
// composer and the transcript make. The server decides again what a picture is; nothing here is trusted.
//
//   shrink(file)                      -> { blob, name } | throws { code: 'type' }
//   uploadPicture(backend, cid, ...)  POST   /brain/v2/chats/{cid}/pictures?name=  -> { ok, picture } | { ok: false, code }
//   discardPicture(backend, cid, id)  DELETE /brain/v2/chats/{cid}/pictures/{id}   (an upload no message took)
//   picturesOf(backend, cid)          GET    /brain/v2/chats/{cid}/pictures        -> [{ id, name, mime, request_ids }]
//   pictureUrl(backend, cid, id)      GET    /brain/v2/chats/{cid}/pictures/{id}   -> a blob address of the stored picture
//   pictureFile(backend, cid, id)     the same read                                -> { url, blob }
import { useEffect, useMemo, useRef, useState } from 'react'
import { oneRead } from '../../live/oneRead.js'

export const PICTURE_MAX = 5
export const LONGEST_SIDE = 1568
const NAME = /\.(jpe?g|png|webp|gif|heic|heif)$/i

export const isPictureFile = (file) => String(file?.type || '').startsWith('image/') || NAME.test(file?.name || '')

export async function shrink(file, { bitmap = (f) => createImageBitmap(f, { imageOrientation: 'from-image' }),
  canvas = () => document.createElement('canvas') } = {}) {
  let image
  try { image = await bitmap(file) } catch { throw Object.assign(new Error('type'), { code: 'type' }) }
  const scale = Math.min(1, LONGEST_SIDE / Math.max(image.width, image.height))
  const width = Math.max(1, Math.round(image.width * scale))
  const height = Math.max(1, Math.round(image.height * scale))
  const surface = canvas()
  surface.width = width
  surface.height = height
  const context = surface.getContext('2d')
  const png = file.type === 'image/png'
  if (!png) { context.fillStyle = 'white'; context.fillRect(0, 0, width, height) }
  context.drawImage(image, 0, 0, width, height)
  image.close?.()
  const type = png ? 'image/png' : 'image/jpeg'
  const blob = await new Promise((resolve) => surface.toBlob(resolve, type, 0.88))
  if (!blob) throw Object.assign(new Error('type'), { code: 'type' })
  return { blob, name: file.name || 'picture' }
}

const route = (cid, id = '') => `/brain/v2/chats/${encodeURIComponent(cid)}/pictures${id ? '/' + encodeURIComponent(id) : ''}`

export async function uploadPicture(backend, cid, blob, name, signal, confirmed = false) {
  try {
    const response = await backend.request(`${route(cid)}?name=${encodeURIComponent(name)}${confirmed ? '&confirmed=true' : ''}`,
      { method: 'POST', headers: { 'Content-Type': blob.type }, body: blob, signal })
    const body = await response.json().catch(() => ({}))
    if (response.status === 202 && body.confirm) return { ask: body.page_count }
    if (response.ok && typeof body.id === 'string') return { ok: true, picture: body }
    return { ok: false, code: body.code || 'picture_failed' }
  } catch (error) {
    return { ok: false, code: error?.name === 'AbortError' ? 'aborted' : 'picture_failed' }
  }
}

export async function discardPicture(backend, cid, id) {
  try { await backend.request(route(cid, id), { method: 'DELETE' }) } catch { /* the upload stays unattached: nothing is lost */ }
}

export async function picturesOf(backend, cid, signal) {
  try {
    const response = await backend.request(route(cid), { signal })
    const body = response.ok ? await response.json() : []
    return Array.isArray(body) ? body : []
  } catch { return [] }
}

/** request id -> the pictures sent with that message. Read once the open chat's messages are there, and again only when a
 *  message came that may carry one (not one this window sent without, `rt.plain`; not one Kalmex began) or one is gone. */
export function useSentPictures(backend, rt) {
  const { cid, historyReady, plain } = rt
  const { order, requests } = rt.state
  const [sent, setSent] = useState({})
  const seen = useRef(new Set())
  const chat = useMemo(() => {
    const controller = new AbortController()
    return { stop: () => controller.abort(), read: oneRead(async () => {
      const list = await picturesOf(backend, cid, controller.signal)
      if (controller.signal.aborted) return
      const by = {}
      for (const p of list) for (const id of p.request_ids || []) (by[id] ||= []).push(p)
      setSent(old => (JSON.stringify(old) === JSON.stringify(by) ? old : by))
    }) }
  }, [backend, cid])
  useEffect(() => () => { chat.stop(); seen.current = new Set(); setSent({}) }, [chat])
  useEffect(() => {
    if (!cid || !backend || !historyReady) return
    const before = seen.current
    seen.current = new Set(order)
    const mayCarry = id => !before.has(id) && !plain?.current[id] && ['person', 'retry'].includes(requests[id]?.origin)
    if (order.some(mayCarry) || [...before].some(id => !seen.current.has(id))) chat.read()
  }, [chat, backend, cid, historyReady, order, requests, plain])
  return sent
}

const FILES = new Map()
/** The stored picture, read once: { url, blob }. */
export function pictureFile(backend, cid, id) {
  const key = `${cid}/${id}`
  if (!FILES.has(key)) {
    FILES.set(key, backend.request(route(cid, id)).then(async (response) => {
      if (!response.ok) throw new Error('picture')
      const blob = await response.blob()
      return { url: URL.createObjectURL(blob), blob }
    }).catch((error) => { FILES.delete(key); throw error }))
  }
  return FILES.get(key)
}
export const pictureUrl = (backend, cid, id) => pictureFile(backend, cid, id).then(file => file.url)

/** A picture in the composer outlives a reload as its stored upload: the ids of the ready ones are kept for this tab
 *  (sessionStorage, ids only), and a screen that opens with an empty composer asks the server for those that no message
 *  took. Their preview is not the browser's blob (gone with the page) but the stored picture itself. */
export function useKeptPictures(backend, cid, pics, setPics) {
  const key = `kalmex.pictures.${cid || ''}`
  useEffect(() => {
    if (!cid || !backend) return undefined
    let ids = []
    try { ids = JSON.parse(sessionStorage.getItem(key) || '[]') } catch { /* storage can be unavailable */ }
    if (!ids.length || pics.length) return undefined
    const controller = new AbortController()
    picturesOf(backend, cid, controller.signal).then(list => {
      if (controller.signal.aborted) return
      const back = list.filter(p => ids.includes(p.id) && !(p.request_ids || []).length)
        .map(p => ({ key: `kept-${p.id}`, ...p, state: 'ready', preview: null }))
      if (back.length) setPics(prev => (prev.length ? prev : back))
    })
    return () => controller.abort()
  }, [cid, backend]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!cid) return
    try {
      const ready = pics.filter(p => p.state === 'ready' && p.id).map(p => p.id)
      if (ready.length) sessionStorage.setItem(key, JSON.stringify(ready))
      else if (!pics.some(p => p.state === 'uploading')) sessionStorage.removeItem(key)
    } catch { /* storage can be unavailable */ }
  }, [pics, key, cid])
}
