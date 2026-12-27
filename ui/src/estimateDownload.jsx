import { useState } from 'react'
import { Download } from 'lucide-react'
import { Btn } from './kit'

export function EstimateDownload({ revision, version, prepare }) {
  const [error, fail] = useState('')
  function download() {
    fail('')
    try {
      const body = JSON.stringify(prepare(), null, 2)
      const link = document.createElement('a')
      link.href = URL.createObjectURL(new Blob([body], { type: 'application/json' }))
      const suffix = version ? '-E' + version : ''
      link.download = 'Vouch-R' + revision + suffix + '-estimate.json'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    } catch (e) {
      fail(e.message)
    }
  }
  return (
    <div className="fam-line">
      <Btn kind="plain" icon={Download} onClick={download}>Download estimate JSON</Btn>
      <small>All Hands Build · Includes private costs and rates. Keep internal.</small>
      {error && <p role="alert">{error}</p>}
    </div>
  )
}
