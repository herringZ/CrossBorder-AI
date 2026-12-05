/**
 * DSH-equivalent MCP client probe (T002).
 *
 * Uses the EXACT SDK that @deepseek-ai/dsh-mcp-client@0.2.2-rc.5 depends on:
 * `@modelcontextprotocol/client` (2.2.0), resolved from the running DSH install.
 * It connects to the CrossBorder AI Remote MCP server over Streamable HTTP with a
 * Bearer token, lists tools, and calls system_ping — proving the DSH protocol stack
 * can discover and invoke the tool, WITHOUT installing anything into the DSH profile.
 *
 * Run (server must already be running), via DSH's Electron-as-Node:
 *   ELECTRON_RUN_AS_NODE=1 "<DSH_NODE_EXECUTABLE>" dsh_client_probe.cjs
 * Env:
 *   MCP_URL    default http://127.0.0.1:8000/mcp
 *   MCP_TOKEN  required
 */
const { createRequire } = require('node:module')

const MCP_URL = process.env.MCP_URL || 'http://127.0.0.1:8000/mcp'
const MCP_TOKEN = process.env.MCP_TOKEN || ''
if (!MCP_TOKEN) { console.error('MCP_TOKEN is not set'); process.exit(2) }

const req = createRequire(process.env.DSH_INSTALL_DIR + '/package.json')
const sdk = req('@modelcontextprotocol/client')
const { Client, StreamableHTTPClientTransport } = sdk
if (!Client || !StreamableHTTPClientTransport) {
  console.error('SDK missing Client/StreamableHTTPClientTransport:', Object.keys(sdk).slice(0, 10))
  process.exit(2)
}

const results = []
function check(name, ok, evidence = '') {
  results.push(!!ok)
  console.log((ok ? 'PASS' : 'FAIL') + '  ' + name + (evidence ? '  | ' + evidence : ''))
}

;(async () => {
  const client = new Client(
    { name: 'dsh-mcp-client-probe', version: '0.0.1' },
    { capabilities: {} },
  )
  const transport = new StreamableHTTPClientTransport(new URL(MCP_URL), {
    requestInit: { headers: { Authorization: `Bearer ${MCP_TOKEN}` } },
  })

  await client.connect(transport)
  check('connect + initialize via @modelcontextprotocol/client 2.2.0', true, 'url=' + MCP_URL)
  try {
    const pv = client.getNegotiatedProtocolVersion && client.getNegotiatedProtocolVersion()
    const sv = client.getServerVersion && client.getServerVersion()
    console.log('  negotiatedProtocol=' + pv + '  serverInfo=' + JSON.stringify(sv))
  } catch (e) { console.log('  (version probe skipped: ' + e.message + ')') }

  const tools = await client.listTools()
  const names = (tools.tools || []).map(t => t.name)
  check('listTools discovers system_ping', names.includes('system_ping'), 'tools=' + JSON.stringify(names))

  const res = await client.callTool({ name: 'system_ping', arguments: { detail: true } })
  const text = (res.content || []).map(b => b.text || '').join('')
  let parsed = null
  try { parsed = JSON.parse(text) } catch {}
  check('callTool system_ping -> status ok', parsed && parsed.status === 'ok',
    'version=' + (parsed && parsed.version) + ' text=' + text.slice(0, 120))

  const bad = await client.callTool({ name: 'does_not_exist', arguments: {} })
  const badText = (bad.content || []).map(b => b.text || '').join('')
  check('callTool unknown tool -> error (abnormal return)', bad.isError === true, 'isError=' + bad.isError + ' text=' + badText.slice(0, 80))

  await client.close()
  const passed = results.filter(Boolean).length
  console.log('\nDSH-PROBE SUMMARY ' + passed + '/' + results.length + ' checks passed')
  process.exit(passed === results.length ? 0 : 1)
})().catch((e) => {
  console.error('PROBE ERROR:', e && (e.stack || e.message || e))
  process.exit(1)
})
