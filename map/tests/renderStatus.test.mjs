import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { test } from 'node:test'
import { compileScript, parse } from 'vue/compiler-sfc'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'

const url = new URL('../src/components/data/RenderStatus.vue', import.meta.url)
const { descriptor } = parse(readFileSync(url, 'utf8'))
const script = stripTypeScriptTypes(compileScript(descriptor, { id: 'render-status', inlineTemplate: true }).content, { mode: 'transform' })
  .replace(/^import (.*?) from ['"]([^'"]+)['"];?$/gm, (_line, binding, specifier) =>
    specifier === '../../api/api' ? 'const retryRender = async () => ({})' : `import ${binding} from ${JSON.stringify(import.meta.resolve(specifier))}`)
const component = (await import(`data:text/javascript;base64,${Buffer.from(script).toString('base64')}`)).default

test('tile budget failures have a short explanation and collapsed full diagnostics', async () => {
  const error = 'Tippecanoe failed (110): Read 194311 features\nTile 0/0/0 >2097152 could not make tile small enough'
  const html = await renderToString(createSSRApp(component, { render: { status: 'failed', error } }))
  assert.match(html, /单个瓦片超过 2 MiB/)
  assert.match(html, /<details><summary>查看处理记录<\/summary><pre>/)
  assert.doesNotMatch(html, /<details[^>]*\sopen/)
  assert.match(html, /Read 194311 features/)
})

test('other failures keep their first diagnostic line visible with full log available', async () => {
  const html = await renderToString(createSSRApp(component, { render: { status: 'failed', error: 'Missing source\nDiagnostic detail' } }))
  assert.match(html, /failure-summary[^>]*>Missing source/)
  assert.match(html, /Diagnostic detail/)
})
