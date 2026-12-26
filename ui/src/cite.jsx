import { useState } from 'react'
import { Btn } from './kit'
import { title, val } from './views'

export function Cite({ entry, file, index, preview, busy, study }) {
  const [reason, write] = useState('')
  return (
    <div className="rateEditor">
      <p>
        R{study.rev} · {title(entry.field)} · {val(entry.field, study.model.params[entry.field])} →{' '}
        {val(entry.field, entry.value)}
      </p>
      <label>
        Reason for choosing this value
        <input
          className="fam-input"
          maxLength={300}
          value={reason}
          disabled={busy}
          onChange={(e) => write(e.target.value)}
        />
      </label>
      <Btn
        className="text"
        disabled={busy || !reason.trim()}
        onClick={() => preview('cite', { file, index, reason })}
      >
        Preview source decision
      </Btn>
    </div>
  )
}
