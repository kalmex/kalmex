// Save and Share of a picture Kalmex made: the stored file itself, never painted again.
//
//   savePicture(file, name)    a download under its own name; file: { url, blob } of pictures.js
//   sharePicture(file, name)   the device's own share sheet where it takes files (phones, most desktops); else the picture goes to
//                              the clipboard, ready to paste -> 'copied'

export async function savePicture({ url }, name) {
  const a = document.createElement('a')
  a.href = url
  a.download = name || 'picture.png'
  document.body.appendChild(a)
  a.click()
  a.remove()
}

export async function sharePicture({ blob }, name, nav = navigator) {
  const files = [new File([blob], name || 'picture.png', { type: blob.type })]
  if (nav.canShare?.({ files })) {
    try { await nav.share({ files }) } catch (error) { if (error?.name !== 'AbortError') throw error }     // closed again: nothing to say
    return 'shared'
  }
  await nav.clipboard.write([new ClipboardItem({ [blob.type]: blob })])
  return 'copied'
}
