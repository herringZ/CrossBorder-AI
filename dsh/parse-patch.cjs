// Dev helper: parse bundle patch YAML with the js-yaml bundled in the DSH install.
// Run with the DSH Electron runtime as Node:
//   ELECTRON_RUN_AS_NODE=1 "<DSH_NODE_EXECUTABLE>" parse-patch.cjs <patch>...
const fs = require('node:fs')
const { createRequire } = require('node:module')
const req = createRequire(process.env.DSH_INSTALL_DIR + '/package.json')
const yaml = req('js-yaml')
for (const f of process.argv.slice(2)) {
  const doc = yaml.load(fs.readFileSync(f, 'utf8'))
  const rows = (doc[0] && doc[0].insert) ? doc[0].insert : []
  console.log('PARSED ' + f)
  console.log('  entries=' + doc.length + ' insertRows=' + rows.length + ' -> ' + JSON.stringify(rows))
}
