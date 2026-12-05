# Static / local self-check for the T001 DSH demo bundles.
# Does NOT install anything and does NOT modify the DSH installation or profile.
# Usage:  pwsh -File E:\Project\crossborder-ai\dsh\verify-demo.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host '=== [1] DSH CLI version (dynamic) ==='
& dsh --version

Write-Host '=== [2] node --check index.js (dynamic syntax check) ==='
node --check (Join-Path $root 'demo-plugin\index.js')

Write-Host '=== [3] Parse bundle manifests (dynamic JSON parse) ==='
node -e "for (const f of process.argv.slice(1)) { JSON.parse(require('node:fs').readFileSync(f,'utf8')); console.log('OK ' + f) }" `
  (Join-Path $root 'demo-plugin\package.json') `
  (Join-Path $root 'demo-plugin\locale\en.json') `
  (Join-Path $root 'demo-plugin\locale\zh.json') `
  (Join-Path $root 'mcp-bundle-example\package.json') `
  (Join-Path $root 'mcp-bundle-example\locale\en.json') `
  (Join-Path $root 'mcp-bundle-example\locale\zh.json')

Write-Host '=== [4] Bundle patch structural sanity (dynamic) ==='
node -e "const fs=require('node:fs'); for (const f of process.argv.slice(1)) { const t=fs.readFileSync(f,'utf8'); if(!/^\s*-\s*insert:/m.test(t)) throw new Error('no insert block: '+f); if(!/name:\s*'?@/.test(t)) throw new Error('no package name row: '+f); console.log('OK ' + f) }" `
  (Join-Path $root 'demo-plugin\cordis.patch.yml') `
  (Join-Path $root 'mcp-bundle-example\cordis.patch.yml')

Write-Host '=== [5] demo-plugin apply() self-check (dynamic, mock ctx) ==='
Push-Location (Join-Path $root 'demo-plugin')
try { node test-apply.mjs } finally { Pop-Location }

Write-Host ''
Write-Host 'All local checks passed. Installation into a profile is intentionally NOT performed here.'
