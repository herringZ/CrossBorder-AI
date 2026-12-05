// Dev helper: validate the demo plugin's ToolDefinition with the REAL
// @deepseek-ai/dsh-tools (0.2.2-rc.5) schema validators from the running install.
// Run with the DSH Electron runtime as Node:
//   ELECTRON_RUN_AS_NODE=1 "<DSH_NODE_EXECUTABLE>" dts-validate.cjs <demo-plugin/index.js>
const { pathToFileURL } = require('node:url')
const { createRequire } = require('node:module')

const req = createRequire(process.env.DSH_INSTALL_DIR + '/package.json')
const D = req('@deepseek-ai/dsh-tools')

;(async () => {
  const mod = await import(pathToFileURL(process.argv[2]).href)
  const registered = []
  const mockCtx = {
    tools: { register(def) { registered.push(def); return () => {} } },
    effect(cb) { return cb() },
    logger: { info() {} },
  }
  mod.apply(mockCtx, { greeting: 'x' })
  const tool = registered[0]
  if (!tool) throw new Error('apply() registered no tool')

  // Exactly the checks ctx.tools.register() performs (src/index.ts:128-153).
  D.assertSupportedJsonSchema(tool.output.schema)
  if (typeof tool.output.render !== 'function') throw new Error('output.render missing')

  // Projection to the model-facing ToolSchema (src/schema.ts:641-646).
  const schema = D.projectToolSchema(tool, true)
  D.assertSupportedJsonSchema(schema.parameters)

  console.log('REAL-VALIDATION PASS')
  console.log('  tool name      : ' + schema.name)
  console.log('  output schema  : ' + JSON.stringify(tool.output.schema))
  console.log('  params schema  : ' + JSON.stringify(schema.parameters))
  console.log('  projected keys : ' + Object.keys(schema).join(','))
})().catch((e) => { console.error(e); process.exit(1) })
