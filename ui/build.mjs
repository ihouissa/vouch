import { build } from 'esbuild'
import { cp, mkdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
process.chdir(fileURLToPath(new URL('.', import.meta.url)))
const outdir = '../.work/ui'
await mkdir(outdir, { recursive: true })
await build({
  absWorkingDir: process.cwd(),
  entryPoints: ['src/app.jsx'],
  outdir,
  loader: { '.woff2': 'file', '.woff': 'file' },
  assetNames: 'fonts/[name]',
  bundle: true,
  minify: true,
  jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"production"' },
  target: 'es2022',
})
await cp('index.html', outdir + '/index.html')
await cp('public/logos/vouch', outdir + '/logos/vouch', { recursive: true })
