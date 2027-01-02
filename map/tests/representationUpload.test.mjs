import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/api/api.ts'
import { uploadRepresentationPackage } from '../src/api/urbanRepresentation.ts'

function xhrFixture(t) {
  const requests = []
  class UploadRequest {
    upload = {}
    status = 0
    responseText = ''
    open(method, url) { this.method = method; this.url = url }
    send(body) { this.body = body; this.sent = true }
    getResponseHeader(name) { return name.toLowerCase() === 'x-trace-id' ? 'header-trace' : null }
    abort() { this.aborted = true; this.onabort?.() }
    finish(status, body) {
      this.status = status
      this.responseText = typeof body === 'string' ? body : JSON.stringify(body)
      this.onload?.()
    }
    constructor() { requests.push(this) }
  }
  const previous = globalThis.XMLHttpRequest
  globalThis.XMLHttpRequest = UploadRequest
  t.after(() => {
    if (previous === undefined) delete globalThis.XMLHttpRequest
    else globalThis.XMLHttpRequest = previous
  })
  return requests
}

function payload() {
  return { name: ' 示例模型 ', description: ' 说明 ', file: new File([new Uint8Array([1, 2, 3])], 'model.zip', { type: 'application/zip' }) }
}

test('representation package upload posts multipart fields and reports progress and validation phases', async (t) => {
  const requests = xhrFixture(t)
  const events = []
  const uploading = uploadRepresentationPackage('model', payload(), {
    onProgress: (loaded, total) => events.push([loaded, total]),
    onUploaded: () => events.push('validating'),
  })
  assert.equal(requests.length, 1)
  const xhr = requests[0]
  assert.equal(xhr.method, 'POST')
  assert.equal(xhr.url, '/api/urban-representation/model-packages')
  assert.ok(xhr.body instanceof FormData)
  assert.equal(xhr.body.get('name'), '示例模型')
  assert.equal(xhr.body.get('description'), '说明')
  assert.equal(xhr.body.get('file').name, 'model.zip')
  xhr.upload.onprogress({ lengthComputable: true, loaded: 10, total: 20 })
  xhr.upload.onload()
  assert.deepEqual(events, [[10, 20], 'validating'])
  xhr.finish(201, { item: { id: 'pkg', kind: 'model' }, deduplicated: false })
  assert.deepEqual(await uploading, { item: { id: 'pkg', kind: 'model' }, deduplicated: false })
})

test('representation package upload supports the data endpoint and deduplicated responses', async (t) => {
  const requests = xhrFixture(t)
  const uploading = uploadRepresentationPackage('dataset', payload())
  assert.equal(requests[0].url, '/api/urban-representation/data-packages')
  requests[0].finish(200, { item: { id: 'pkg' }, deduplicated: true })
  assert.equal((await uploading).deduplicated, true)
})

test('representation package upload exposes server validation errors without the trace suffix in description', async (t) => {
  const requests = xhrFixture(t)
  const uploading = uploadRepresentationPackage('dataset', payload())
  requests[0].finish(422, { code: 'REPRESENTATION_PACKAGE_INVALID', message: '包校验失败：缺少 runtime.type', detail: { errors: ['缺少 runtime.type'] }, trace_id: 'server-trace' })
  await assert.rejects(uploading, error => error instanceof ApiError
    && error.status === 422
    && error.code === 'REPRESENTATION_PACKAGE_INVALID'
    && error.description === '包校验失败：缺少 runtime.type'
    && error.traceId === 'header-trace'
    && error.message.includes('header-trace'))
})

test('representation package upload supports cancellation and ignores an already aborted signal', async (t) => {
  const requests = xhrFixture(t)
  const controller = new AbortController()
  const uploading = uploadRepresentationPackage('model', payload(), { signal: controller.signal })
  controller.abort()
  await assert.rejects(uploading, error => error.name === 'AbortError' && !(error instanceof ApiError))
  assert.equal(requests[0].aborted, true)

  const alreadyAborted = new AbortController()
  alreadyAborted.abort()
  await assert.rejects(uploadRepresentationPackage('model', payload(), { signal: alreadyAborted.signal }), { name: 'AbortError' })
  assert.equal(requests.length, 1)
})

test('representation package upload maps transport failures to a retryable network error', async (t) => {
  const requests = xhrFixture(t)
  const uploading = uploadRepresentationPackage('model', payload())
  requests[0].onerror()
  await assert.rejects(uploading, error => error instanceof ApiError && error.status === 0 && error.code === 'NETWORK_ERROR')
})
