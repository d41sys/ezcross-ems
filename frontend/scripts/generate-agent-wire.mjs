import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { basename, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'

const source = 'harness/packages/ezc-wire/src/types.ts'
const entry = fileURLToPath(new URL(`../../${source}`, import.meta.url))
const outDir = fileURLToPath(new URL('../lib/agent/generated/', import.meta.url))
const check = process.argv.includes('--check')
const program = ts.createProgram([entry], {
  declaration: true,
  module: ts.ModuleKind.ESNext,
  newLine: ts.NewLineKind.LineFeed,
  noEmitOnError: true,
  strict: true,
  target: ts.ScriptTarget.ES2017,
  types: [],
})

const result = program.emit(undefined, (filename, contents) => {
  const path = join(outDir, basename(filename).replace(/^types\./, 'ezc-wire.'))
  const generated = `// Generated from ${source}. Update with pnpm generate:agent-wire.\n${contents}`
  if (!check) {
    mkdirSync(outDir, { recursive: true })
    writeFileSync(path, generated)
  } else {
    let actual
    try {
      actual = readFileSync(path, 'utf8')
    } catch (error) {
      if (error.code !== 'ENOENT') throw error
    }
    if (actual !== generated) {
      console.error(`${basename(path)} is missing or stale. Run pnpm generate:agent-wire.`)
      process.exitCode = 1
    }
  }
})

if (result.emitSkipped) {
  console.error(ts.formatDiagnosticsWithColorAndContext(result.diagnostics, ts.sys))
  process.exitCode = 1
}
