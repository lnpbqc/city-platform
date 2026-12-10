export interface RecordedVideo { blob: Blob; extension: 'mp4' | 'webm'; mime: string }
export const videoAbortError = () => new DOMException('视频生成已取消', 'AbortError')
const formats = ['video/mp4;codecs=avc1.42E01E', 'video/mp4', 'video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm']

export function videoMime(Recorder: typeof MediaRecorder): string {
  const mime = formats.find(item => Recorder.isTypeSupported(item))
  if (!mime) throw new Error('当前浏览器不支持视频编码，请使用新版 Chrome 或 Edge。')
  return mime
}

/** Canvas-only recording, without desktop/microphone capture or a permission prompt. */
export function recordVideoCanvas(canvas: HTMLCanvasElement, signal: AbortSignal, Recorder = globalThis.MediaRecorder) {
  if (signal.aborted) throw videoAbortError()
  if (!Recorder || typeof canvas.captureStream !== 'function') throw new Error('当前浏览器不支持画布视频录制，请使用新版 Chrome 或 Edge。')
  const mime = videoMime(Recorder)
  const stream = canvas.captureStream(24)
  let recorder: MediaRecorder
  try { recorder = new Recorder(stream, { mimeType: mime, videoBitsPerSecond: 7_000_000 }) }
  catch (error) { stream.getTracks().forEach(track => track.stop()); throw error }
  const chunks: Blob[] = []
  let settled = false, finishing = false, timeout: ReturnType<typeof setTimeout> | undefined
  let resolve: (video: RecordedVideo) => void, reject: (error: unknown) => void
  const result = new Promise<RecordedVideo>((yes, no) => { resolve = yes; reject = no })
  // The caller may be waiting for its final frame before it awaits the recording.
  void result.catch(() => {})
  const clean = () => {
    signal.removeEventListener('abort', abort)
    if (timeout !== undefined) clearTimeout(timeout)
    stream.getTracks().forEach(track => track.stop())
    recorder.ondataavailable = null; recorder.onstop = null; recorder.onerror = null
  }
  const fail = (error: unknown) => {
    if (settled) return
    settled = true
    clean()
    try { if (recorder.state !== 'inactive') recorder.stop() } catch { /* already stopped */ }
    reject(error)
  }
  const abort = () => fail(videoAbortError())
  recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data) }
  recorder.onerror = () => fail(new Error('浏览器视频编码失败，请关闭其他高负载页面后重试。'))
  recorder.onstop = () => {
    if (settled) return
    if (!finishing) { fail(new Error('视频编码意外中断，未生成完整视频。')); return }
    settled = true
    const actualMime = recorder.mimeType || mime
    const blob = new Blob(chunks, { type: actualMime })
    clean()
    if (blob.size < 1024) { reject(new Error('录制结果为空或不完整，未生成视频。')); return }
    resolve({ blob, mime: actualMime, extension: actualMime.startsWith('video/mp4') ? 'mp4' : 'webm' })
  }
  signal.addEventListener('abort', abort, { once: true })
  try { recorder.start(1000) } catch (error) { fail(error); throw error }
  return { stream, result,
    finish() {
      if (!settled && recorder.state !== 'inactive') {
        finishing = true
        timeout = setTimeout(() => fail(new Error('视频封装超时，请重新生成。')), 10000)
        try { recorder.stop() } catch (error) { fail(error) }
      }
      return result
    },
    cancel: abort,
  }
}
