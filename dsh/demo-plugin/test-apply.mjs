/**
 * Local self-check for @local/dsh-demo-plugin.
 *
 * Runs `apply()` against a minimal mock Cordis Context that records
 * `ctx.tools.register()` calls, then executes the registered tool and renders
 * its output. This proves the plugin's registration + execution logic without
 * needing a running DSH profile. It does NOT prove the real Loader/Registry
 * wiring — that is covered by the manual install steps in README.md.
 *
 * Run:  node test-apply.mjs
 */
import { apply, inject, name } from './index.js'

const registered = []
const disposed = []
const logs = []

const mockCtx = {
  tools: {
    register(definition) {
      registered.push(definition)
      return () => disposed.push(definition.name)
    },
  },
  // Cordis ctx.effect(callback) runs the callback now and tracks its disposer.
  effect(callback) {
    const dispose = callback()
    return dispose
  },
  logger: { info: (message) => logs.push(message) },
}

apply(mockCtx, { greeting: 'hi' })

if (!inject.includes('tools')) throw new Error('inject must declare "tools"')
if (name !== 'dsh-demo-plugin') throw new Error(`unexpected plugin name: ${name}`)
if (registered.length !== 1) throw new Error(`expected 1 registered tool, got ${registered.length}`)

const tool = registered[0]
if (tool.name !== 'demo_echo') throw new Error(`unexpected tool name: ${tool.name}`)
if (typeof tool.execute !== 'function') throw new Error('tool.execute missing')
if (typeof tool.output?.render !== 'function') throw new Error('tool.output.render missing')
if (tool.output.schema?.type !== 'string') throw new Error('tool.output.schema must be a string schema')

const value = await tool.execute({ text: 'pong' })
if (value !== 'demo_echo: pong') throw new Error(`unexpected execute result: ${value}`)

const blocks = tool.output.render({ text: 'pong' }, value)
if (!Array.isArray(blocks) || blocks[0]?.type !== 'text' || blocks[0]?.text !== value) {
  throw new Error(`unexpected render blocks: ${JSON.stringify(blocks)}`)
}

console.log('PASS test-apply.mjs')
console.log(`  plugin        : ${name}`)
console.log(`  inject        : ${JSON.stringify(inject)}`)
console.log(`  registered    : ${tool.name} (output schema type=${tool.output.schema.type})`)
console.log(`  execute()     : ${value}`)
console.log(`  render()      : ${JSON.stringify(blocks)}`)
console.log(`  activation log: ${logs[0] ?? '(none)'}`)
