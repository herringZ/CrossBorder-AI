/**
 * @local/dsh-demo-plugin — minimal Host plugin for the T001 DSH 0.2.2-rc.5 validation.
 *
 * Loaded by the Cordis Loader from the `dsh-demo-plugin` insert row in cordis.patch.yml.
 * It demonstrates the two core host-side mechanisms verified in T001:
 *
 *   1) plugin activation via `export function apply(ctx, config)` (Host plugin export form A);
 *   2) model-facing tool registration via `ctx.tools.register(definition)`.
 *
 * The tool definition below is written as a plain ToolDefinition object so that a
 * locally linked bundle needs no `node_modules` and loads with zero external imports.
 * Its shape is exactly what `defineTool()` from `@deepseek-ai/dsh-tools` produces
 * (see VALIDATION.md §4 / src/schema.ts:555-633), and `ctx.tools.register()` accepts
 * it directly (src/index.ts:128-153). In a normally published bundle you would instead
 * `import { defineTool } from '@deepseek-ai/dsh-tools'` and wrap this object with it.
 */

export const name = 'dsh-demo-plugin'

// Declare the Cordis services this plugin needs; the plugin stays inactive in a
// profile without `ctx.tools` instead of throwing.
export const inject = ['tools']

const DEMO_ECHO_TOOL = {
  name: 'demo_echo',
  description: 'Echo the supplied text back to the caller. Minimal demo tool for DSH plugin validation.',
  // Parameter schema is the raw JSON Schema form that defineTool() compiles to.
  parameters: {
    type: 'object',
    properties: {
      text: { type: 'string', description: 'Text to echo back.' },
    },
    required: ['text'],
    additionalProperties: false,
  },
  output: {
    schema: { type: 'string' },
    render(_args, value) {
      return [{ type: 'text', text: String(value) }]
    },
  },
  async execute(args) {
    return `demo_echo: ${String(args?.text ?? '')}`
  },
}

export function apply(ctx, config) {
  const settings = config ?? {}
  // ctx.effect owns the registration: it is disposed automatically when the plugin unloads.
  ctx.effect(() => ctx.tools.register(DEMO_ECHO_TOOL))
  if (typeof ctx.logger?.info === 'function') {
    ctx.logger.info(
      `[dsh-demo-plugin] activated; registered tool "demo_echo" (greeting=${settings.greeting ?? 'default'})`,
    )
  }
}
