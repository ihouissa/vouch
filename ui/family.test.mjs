import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

test('workspace styles load below family controls with local Inter and Arabic fonts', async () => {
  const { outputFiles } = await build({
    absWorkingDir: fileURLToPath(new URL('.', import.meta.url)),
    entryPoints: ['src/look.css'],
    loader: { '.woff2': 'file', '.woff': 'file' },
    assetNames: 'fonts/[name]',
    bundle: true,
    minify: true,
    outdir: 'out',
    write: false,
  })
  const css = outputFiles.find((file) => file.path.endsWith('.css')).text
  assert.match(css, /^@layer theme,base,old,components,utilities;@layer old\{/)
  assert.match(css, /@layer components\{[^]*?\.fam-btn\{/)
  assert.doesNotMatch(css, /inter\.woff2|url\(["']?https?:/)
  const faces = [
    ...['latin', 'latin-ext', 'greek', 'greek-ext', 'cyrillic', 'cyrillic-ext', 'vietnamese'].map(
      (part) => 'inter-' + part + '-wght-normal.woff2',
    ),
    ...[400, 500, 600].flatMap((weight) =>
      ['woff', 'woff2'].map((ext) => 'ibm-plex-sans-arabic-arabic-' + weight + '-normal.' + ext),
    ),
  ]
  for (const face of faces) {
    const font = 'fonts/' + face
    assert.ok(css.includes(font))
    assert.ok(outputFiles.some((file) => file.path.endsWith(font) && file.contents.length > 0))
  }
})

test('Vouch ships both themes and a 180 px PNG for phone home screens', async () => {
  const page = await readFile(new URL('./index.html', import.meta.url), 'utf8')
  const logo = (name) => readFile(new URL('./public/logos/vouch/' + name, import.meta.url))
  assert.match(page, /data-app="vouch"/)
  assert.match(page, /href="\/logos\/vouch\/favicon.svg"/)
  assert.match(page, /href="\/logos\/vouch\/apple-touch-icon.png"/)
  for (const name of [
    'favicon',
    'symbol',
    'symbol-dark',
    'wordmark',
    'wordmark-dark',
    'app-icon',
    'app-icon-dark',
  ]) {
    assert.match((await logo(name + '.svg')).toString(), /<svg/)
  }
  const icon = await logo('apple-touch-icon.png')
  assert.deepEqual([icon.readUInt32BE(16), icon.readUInt32BE(20)], [180, 180])
})
