import { useState } from 'react'
import { Download } from 'lucide-react'
import { Btn } from './kit'

export function BuildingDownload({ path, rev, request, snapshot }) {
  const [busy, work] = useState(false)
  const [error, fail] = useState('')
  const base = path + '/' + rev + '/handoff'
  async function download() {
    work(true)
    fail('')
    try {
      const info = snapshot || (await request(base))
      const response = await fetch('/api/' + base + '/' + info.checksum + '.zip')
      if (!response.ok) throw new Error((await response.json()).error)
      const link = document.createElement('a')
      link.href = URL.createObjectURL(await response.blob())
      link.download = 'Vouch-R' + rev + '-' + info.checksum.slice(0, 8) + '-DRAFT.zip'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 60000)
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <>
      <Btn icon={Download} disabled={busy} onClick={download}>
        {busy ? 'Checking files…' : 'Download review package'}
      </Btn>
      {error && (
        <p className="notice" role="alert">
          {error} {snapshot && 'Ask again for the current records.'}
        </p>
      )}
    </>
  )
}
