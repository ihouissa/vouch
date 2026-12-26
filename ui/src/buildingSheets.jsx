import { useState } from 'react'
import { Minus, Plus, ChevronLeft, ChevronRight } from 'lucide-react'
import { Btn } from './kit'

export function BuildingSheets({ sheet, path, rev }) {
  const [page, turn] = useState(1)
  const [zoom, scale] = useState(1)
  const [failed, fail] = useState(false)
  const base = '/api/' + path + '/' + rev + '/'
  const source = sheet.source
  const image = source
    ? '/api/' + path.split('/building')[0] + '/' + source.file + '/' + source.page
    : base + 'plans/' + page
  function go(n) {
    turn(n)
    fail(false)
    scale(1)
  }
  return (
    <div className="buildingSheets">
      <div className="row wrap">
        {source ? (
          <strong>
            {source.file_name} · p{source.page}
          </strong>
        ) : (
          <>
            <Btn
              icon={ChevronLeft}
              label="Previous sheet"
              disabled={page === 1}
              onClick={() => go(page - 1)}
            />
            <span>
              Sheet {page} of {sheet.pages}
            </span>
            <Btn
              icon={ChevronRight}
              label="Next sheet"
              disabled={page === sheet.pages}
              onClick={() => go(page + 1)}
            />
            <a download href={base + 'plans.pdf'}>
              PDF · R{rev}
            </a>
          </>
        )}
        <div className="row sheetZoom" role="group" aria-label="Drawing zoom">
          <Btn icon={Minus} label="Zoom out" disabled={zoom <= 1} onClick={() => scale(zoom - 0.5)} />
          <Btn onClick={() => scale(1)}>{zoom * 100}%</Btn>
          <Btn icon={Plus} label="Zoom in" disabled={zoom >= 4} onClick={() => scale(zoom + 0.5)} />
        </div>
      </div>
      <div className="sheetScroll" key={image}>
        {failed ? (
          <p role="alert">Unable to load this sheet. Open the PDF to check it.</p>
        ) : (
          <img
            style={{ width: zoom * 100 + '%' }}
            src={image}
            alt={source?.subject || 'Drawing sheet ' + page}
            onError={() => fail(true)}
          />
        )}
      </div>
    </div>
  )
}
