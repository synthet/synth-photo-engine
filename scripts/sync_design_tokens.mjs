#!/usr/bin/env node
/**
 * Copy Gradio design tokens from the sibling design checkout into the backend UI bundle.
 *
 * Source: ../synth-photo-design/dist/gradio-snippet.css, or ../image-scoring-ui (the folder's former name)
 * Target: modules/ui/gradio_design_tokens.css
 */
import { existsSync } from 'node:fs'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..')

// The design checkout's current folder name first, then its former name.
const SOURCE_CANDIDATES = ['synth-photo-design', 'image-scoring-ui'].map((name) =>
  path.resolve(ROOT, '..', name, 'dist', 'gradio-snippet.css'),
)
const SOURCE = SOURCE_CANDIDATES.find((p) => existsSync(p)) ?? SOURCE_CANDIDATES[0]
const TARGET = path.join(ROOT, 'modules', 'ui', 'gradio_design_tokens.css')

async function syncDesignTokens() {
  try {
    await fs.access(SOURCE)
  } catch {
    console.error(`Source not found: ${SOURCE}`)
    console.error('Build the design package first: cd ../synth-photo-design && npm run build')
    process.exit(1)
  }

  const content = await fs.readFile(SOURCE, 'utf8')
  await fs.mkdir(path.dirname(TARGET), { recursive: true })
  await fs.writeFile(TARGET, content, 'utf8')
  console.log(`Synced ${SOURCE} -> ${TARGET}`)
  return { source: SOURCE, target: TARGET }
}

const isMain =
  process.argv[1] &&
  path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url))

if (isMain) {
  await syncDesignTokens()
}

export { syncDesignTokens, SOURCE, TARGET }
