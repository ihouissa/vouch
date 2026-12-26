import { X, FlipHorizontal, ChevronUp, ChevronDown } from 'lucide-react'
import { Btn } from './kit'
import { span } from './inspect'

const format = (v) => Number(v.toFixed(3))
export const defaults = {
  tool: null,
  compact: false,
  axis: null,
  position: 0,
  reverse: false,
  hidden: [],
  points: [],
  snap: true,
}
export function Inspect({ state: s, update, scene, model, labels, skin }) {
  const measure = span(s.points)
  const range =
    s.axis == null
      ? null
      : [scene.bounds.min.getComponent(s.axis), scene.bounds.max.getComponent(s.axis)]
  const types = [...new Set(model.elements.map((e) => e.type))].filter(
    (t) => skin || !['roof', 'wall'].includes(t),
  )
  function setAxis(axis) {
    if (axis == null) return update({ axis })
    const low = scene.bounds.min.getComponent(axis),
      high = scene.bounds.max.getComponent(axis)
    update({ axis, position: (low + high) / 2 })
  }
  if (s.compact)
    return (
      <div className="inspect floating row">
        <Btn
          icon={ChevronDown}
          label="Expand inspection"
          onClick={() => update({ compact: false, points: s.points })}
        />
        <strong>
          {measure
            ? format(measure.length) + ' m'
            : s.tool === 'Measure'
              ? s.points.length
                ? 'Pick point B'
                : 'Pick point A'
              : s.tool === 'Cut' && range
                ? 'XYZ'[s.axis] + ' · ' + format(s.position) + ' m'
                : s.tool}
        </strong>
        <Btn icon={X} label="Close and reset inspection" onClick={() => update(defaults)} />
      </div>
    )
  return (
    <div className="inspect floating">
      <div className="row">
        {['Measure', 'Cut', 'Layers'].map((tool) => (
          <Btn key={tool} aria-pressed={s.tool === tool} onClick={() => update({ tool })}>
            {tool}
          </Btn>
        ))}
        <Btn
          icon={ChevronUp}
          label="Minimise inspection"
          onClick={() => update({ compact: true, points: s.points })}
        />
        <Btn icon={X} label="Close and reset inspection" onClick={() => update(defaults)} />
      </div>
      {s.tool === 'Cut' && (
        <>
          <div className="row">
            {['X', 'Y', 'Z'].map((a, i) => (
              <Btn key={a} aria-pressed={i === s.axis} onClick={() => setAxis(i)}>
                {a}
              </Btn>
            ))}
            <Btn
              aria-pressed={s.reverse}
              icon={FlipHorizontal}
              label="Reverse cut"
              disabled={!range}
              onClick={() => update({ reverse: !s.reverse })}
            />
            <Btn onClick={() => setAxis(null)}>Clear</Btn>
          </div>
          {range ? (
            <>
              <label>
                Cut at {format(s.position)} m
                <input
                  aria-label="Plane position"
                  type="range"
                  min={range[0]}
                  max={range[1]}
                  step="any"
                  value={s.position}
                  onChange={(e) => update({ position: Number(e.target.value) })}
                />
              </label>
              <small>Visual cut only. Cut faces are open.</small>
            </>
          ) : (
            <small>Choose an axis for a cut in model coordinates.</small>
          )}
        </>
      )}
      {s.tool === 'Layers' && (
        <>
          <div className="layerList">
            {types.map((t) => (
              <label key={t}>
                <input
                  type="checkbox"
                  checked={!s.hidden.includes(t)}
                  onChange={(e) =>
                    update({
                      hidden: e.target.checked ? s.hidden.filter((k) => k !== t) : [...s.hidden, t],
                    })
                  }
                />
                {labels[t]}
              </label>
            ))}
          </div>
          <Btn className="text" onClick={() => update({ hidden: [] })}>
            Restore layers
          </Btn>
        </>
      )}
      {s.tool === 'Measure' && (
        <>
          <div className="row">
            <label>
              <input
                className="fam-check"
                type="checkbox"
                checked={s.snap}
                onChange={(e) => update({ snap: e.target.checked })}
              />
              Snap to vertices
            </label>
            <Btn disabled={!s.points.length} onClick={() => update({ points: [] })}>
              Clear
            </Btn>
          </div>
          {!measure && (
            <small>Pick {s.points.length ? 'a second point' : 'two points'} on visible surfaces.</small>
          )}
          {s.points.map((pt, i) => (
            <small key={i}>
              {i ? 'B' : 'A'} · {pt.id} · {pt.corner ? 'Vertex' : 'Surface'}
              <br />
              {pt.xyz.map(format).join(', ')} m
            </small>
          ))}
          {measure && (
            <>
              <strong>Distance {format(measure.length)} m</strong>
              <small>Δ XYZ · {measure.offsets.map(format).join(', ')} m</small>
            </>
          )}
          <small>Review mesh only. Steel uses section envelopes.</small>
        </>
      )}
      {s.tool !== 'Cut' && range && (
        <small>
          {'XYZ'[s.axis]} cut at {format(s.position)} m
        </small>
      )}
    </div>
  )
}
