import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  Maximize2,
  Minimize2,
  Copy,
  Plus,
  Trash2,
  MessageSquare,
  Box,
  SlidersHorizontal,
  Layers,
  Files,
} from 'lucide-react'
import { Btn, ViewRail, useCompact } from './kit'
import { BuildingOptions } from './buildingOptions'
import { BuildingReview } from './buildingReview'
import { BuildingSheets } from './buildingSheets'
import { BuildingChat } from './buildingQuestions'
import { BuildingDownload } from './buildingDownload'
import { BuildingImpact } from './buildingImpact'
import { BuildingCosts } from './buildingCosts'
import { BuildingLoads } from './buildingLoads'
import { BuildingProgramme } from './buildingProgramme'
import { Scene } from './bim'
import { ScheduleReview } from './schedule'
import { num } from './views'

function Fields({ item, update, fields }) {
  return (
    <div className="rateGrid">
      {Object.entries(fields).map(([key, name]) => {
        const numeric = key !== 'material' && key !== 'name'
        return (
          <label key={key}>
            {name}
            <input
              className="fam-input"
              type={numeric ? 'number' : 'text'}
              step={numeric ? 'any' : undefined}
              maxLength={numeric ? undefined : 80}
              value={item[key]}
              onChange={(e) =>
                update({
                  [key]: numeric && e.target.value !== '' ? Number(e.target.value) : e.target.value,
                })
              }
            />
          </label>
        )
      })}
    </div>
  )
}

function Plan({ area, others, floor, wall, choose }) {
  const points = area.points.slice()
  const x = Math.min(...points.map((p) => p[0])),
    y = Math.min(...points.map((p) => p[1]))
  const w = Math.max(...points.map((p) => p[0])) - x,
    h = Math.max(...points.map((p) => p[1])) - y
  const scale = Math.min(350 / w, 190 / h)
  const pos = ([u, v]) => [210 + (u - x - w / 2) * scale, 126 - (v - y - h / 2) * scale]
  const signed = points.reduce((sum, [a, b], i) => {
    const [c, d] = points[(i + 1) % points.length]
    return sum + (a - x) * (d - y) - (b - y) * (c - x)
  }, 0)
  if (signed < 0) points.splice(1, points.length - 1, ...points.slice(1).reverse())
  return (
    <svg
      className="floorPlan"
      role="img"
      aria-label="Measured outline in drawing coordinates"
      viewBox="0 0 420 252"
    >
      <polygon points={points.map(pos).join(' ')} fill="var(--tint)" stroke="var(--ink)" />
      {others.map((a) => (
        <polygon
          key={a.ref}
          points={a.points.map(pos).join(' ')}
          fill={
            floor.holes.includes(a.ref)
              ? 'white'
              : floor.rooms.some((r) => r.area === a.ref)
                ? 'var(--scene-added)'
                : 'none'
          }
          stroke="var(--muted)"
          strokeDasharray="4 2"
        />
      ))}
      {floor.walls &&
        points.map((p, i) => {
          const [a, b] = pos(p),
            [c, d] = pos(points[(i + 1) % points.length])
          const len = Math.hypot(c - a, d - b)
          return (
            <g key={i} onClick={() => choose(i + 1)}>
              <line
                x1={a}
                y1={b}
                x2={c}
                y2={d}
                strokeWidth="5"
                stroke={
                  floor.walls.sides && !floor.walls.sides.includes(i + 1)
                    ? 'var(--line)'
                    : wall === i + 1
                      ? 'var(--scene-selected)'
                      : 'var(--scene-column)'
                }
              />
              <text
                x={(a + c) / 2 - (14 * (d - b)) / len}
                y={(b + d) / 2 + (14 * (c - a)) / len}
                textAnchor="middle"
                dominantBaseline="middle"
                fill="var(--ink)"
              >
                W{i + 1}
              </text>
            </g>
          )
        })}
    </svg>
  )
}

function Walls({ walls, update, count, wall, choose, interior = false }) {
  const openings = walls.openings
  function add(kind) {
    const id = Math.max(0, ...openings.map((c) => c.id)) + 1
    update({
      openings: [
        ...openings,
        {
          id,
          kind,
          wall,
          offset: 1,
          sill: kind === 'window' ? 1 : 0,
          width: kind === 'window' ? 1.5 : 1,
          height: kind === 'window' ? 1.2 : 2.1,
        },
      ],
    })
  }
  return (
    <>
      <Fields
        item={walls}
        update={update}
        fields={{
          ...(interior ? {} : { height: 'Height (m)' }),
          width: 'Width (mm)',
          material: 'Wall material',
        }}
      />
      {!interior && (
        <p>
          Walls run inside the outline. Use right angles and edges parallel to the drawing axes. Select a
          wall on the plan or below.
        </p>
      )}
      <div className="row wrap">
        <select
          className="fam-input"
          aria-label={interior ? 'New partition opening' : 'New opening wall'}
          value={wall}
          onChange={(e) => choose(Number(e.target.value))}
        >
          {Array.from({ length: count }, (_, i) => (
            <option key={i} disabled={interior && !walls.sides.includes(i + 1)} value={i + 1}>
              W{i + 1}
            </option>
          ))}
        </select>
        {['door', 'window', 'void'].map((k) => (
          <Btn key={k} onClick={() => add(k)}>
            Add {interior ? 'internal ' : ''}
            {k}
          </Btn>
        ))}
      </div>
      <p>
        Measure offsets anticlockwise from the trimmed wall start. Check the plan schedule before use.
      </p>
      {openings.map((cut) => {
        const change = (patch) =>
          update({ openings: openings.map((c) => (c === cut ? { ...cut, ...patch } : c)) })
        return (
          <div className="floorCut" key={cut.id}>
            <div className="row">
              <strong>
                O{cut.id} · {cut.kind}
              </strong>
              <Btn
                label={'Delete opening ' + cut.id}
                icon={Trash2}
                onClick={() => update({ openings: openings.filter((c) => c !== cut) })}
              />
            </div>
            <Fields
              item={cut}
              update={change}
              fields={{
                wall: 'Wall number',
                offset: 'Offset (m)',
                width: 'Width (m)',
                height: 'Height (m)',
                ...(cut.kind === 'door' ? {} : { sill: 'Sill (m)' }),
              }}
            />
          </div>
        )
      })}
    </>
  )
}

function Room({ area, room, update }) {
  const [wall, choose] = useState(1)
  const walls = room.partition
  function change(patch) {
    update({ partition: { ...walls, ...patch } })
  }
  function toggle(n) {
    const sides = walls.sides.includes(n) ? walls.sides.filter((i) => i !== n) : [...walls.sides, n]
    if (!sides.includes(wall)) choose(sides[0])
    change({ sides })
  }
  return (
    <>
      <Fields item={room} update={update} fields={{ height: area.subject + ' clear height (m)' }} />
      <Btn
        className="text"
        onClick={() => {
          choose(1)
          update({
            partition: walls
              ? null
              : { width: 100, material: 'Stud wall', sides: [1, 2, 3, 4], openings: [] },
          })
        }}
      >
        {walls ? 'Remove partitions' : 'Add partitions'} · {area.subject}
      </Btn>
      {walls && (
        <div className="floorCut">
          <p>
            Walls sit outside this clear rectangular room. Omit a side if another wall already encloses
            it. Heights follow the room.
          </p>
          <Plan
            area={area}
            others={[]}
            floor={{ walls }}
            wall={wall}
            choose={(n) => {
              if (walls.sides.includes(n)) choose(n)
            }}
          />
          <div className="row wrap">
            {[1, 2, 3, 4].map((n) => (
              <Btn
                key={n}
                disabled={
                  (walls.sides.length === 1 && walls.sides[0] === n) ||
                  walls.openings.some((c) => c.wall === n)
                }
                aria-pressed={walls.sides.includes(n)}
                onClick={() => toggle(n)}
              >
                W{n}
              </Btn>
            ))}
          </div>
          <Walls interior {...{ walls, wall, choose }} count={4} update={change} />
        </div>
      )}
    </>
  )
}

function Flight({ area, floor, floors, change }) {
  const flights = floor.flights || []
  const flight = flights.find((f) => f.area === area.ref)
  const lower = floors.filter((f) => f.top < floor.top).sort((a, b) => b.top - a.top)
  if (!flight && !lower.length) return null
  function replace(next) {
    const kept = flights.filter((f) => f !== flight)
    change({ flights: next ? [...kept, next] : kept })
  }
  function create(kind) {
    if (!kind) return replace(null)
    const next = flight
      ? { ...flight, kind }
      : {
          kind,
          area: area.ref,
          lower: lower[0].id,
          width: 1,
          material: 'Concrete',
          direction: '+X',
        }
    if (kind === 'stair') next.risers = 16
    else delete next.risers
    replace(next)
  }
  const update = (patch) => replace({ ...flight, ...patch })
  return (
    <div className="floorCut">
      <label>
        Connection through {area.subject}
        <select
          className="fam-input"
          value={flight?.kind || ''}
          onChange={(e) => create(e.target.value)}
        >
          <option value="">Leave open</option>
          <option value="stair">Straight solid stair</option>
          <option value="ramp">Straight solid ramp</option>
        </select>
      </label>
      {flight && (
        <>
          <div className="rateGrid">
            <label>
              Lower slab
              <select
                className="fam-input"
                value={flight.lower}
                onChange={(e) => update({ lower: Number(e.target.value) })}
              >
                {!lower.some((f) => f.id === flight.lower) && (
                  <option value={flight.lower} disabled>
                    Choose level
                  </option>
                )}
                {lower.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Uphill direction
              <select
                className="fam-input"
                value={flight.direction}
                onChange={(e) => update({ direction: e.target.value })}
              >
                {['+X', '-X', '+Y', '-Y'].map((d) => (
                  <option key={d}>{d}</option>
                ))}
              </select>
            </label>
          </div>
          <Fields
            item={flight}
            update={update}
            fields={{
              width: 'Flight width (m)',
              material: 'Material',
              ...(flight.kind === 'stair' ? { risers: 'Risers to landing' } : {}),
            }}
          />
          <p>
            Centred in the opening. Keep the lower slab continuous below the flight. The direction uses
            the upper plan axes.
          </p>
        </>
      )}
    </div>
  )
}

function Floor({ floor, floors, areas, change, pack }) {
  const area = areas.find((a) => a.ref === floor.outline)
  const others = areas.filter((a) => a.receipt === area.receipt && a !== area)
  const [wall, choose] = useState(1)
  return (
    <>
      <label>
        Measured floor outline
        <select
          className="fam-input"
          value={floor.outline}
          onChange={(e) => {
            choose(1)
            change({
              outline: e.target.value,
              holes: [],
              flights: [],
              rooms: [],
              walls: null,
              roof: null,
              ceiling: null,
            })
          }}
        >
          {areas.map((a) => (
            <option key={a.ref} value={a.ref}>
              {a.subject} · {num(a.value)} m² · {a.file_name} p{a.page} · {a.receipt.slice(0, 6)}
            </option>
          ))}
        </select>
      </label>
      <small>Changing the outline resets rooms, cuts, walls and finishes.</small>
      <Plan {...{ area, others, floor, wall, choose }} />
      <div className="row wrap">
        <small>
          {area.sheet} · 1:{area.scale} · {area.source}
        </small>
        <a
          download
          href={
            '/api/packs/' +
            pack.id +
            '/' +
            area.file +
            '/' +
            area.page +
            '/takeoff/' +
            area.receipt +
            '/measured.pdf'
          }
        >
          Marked PDF
        </a>
      </div>
      <Fields
        item={floor}
        update={change}
        fields={{
          name: 'Level name',
          top: 'Floor top (m)',
          thickness: 'Thickness (mm)',
          material: 'Slab material',
        }}
      />
      <details>
        <summary>Placement and rotation</summary>
        <p>
          Place the lower left of the outline bounds. Positive angles turn anticlockwise about this
          point.
        </p>
        <Fields
          item={floor}
          update={change}
          fields={{ x: 'X (m)', y: 'Y (m)', angle: 'Rotation (°)' }}
        />
      </details>
      <h3>Floor openings and rooms</h3>
      {!others.length && (
        <p>Measure the perimeter and inner areas together in one PDF measurement set.</p>
      )}
      {others.map((a) => {
        const room = floor.rooms.find((r) => r.area === a.ref)
        return (
          <div key={a.ref}>
            <label>
              {a.subject} · {num(a.value)} m²
              <select
                className="fam-input"
                value={floor.holes.includes(a.ref) ? 'hole' : room ? 'room' : ''}
                onChange={(e) => {
                  const holes = floor.holes.filter((h) => h !== a.ref),
                    rooms = floor.rooms.filter((r) => r.area !== a.ref)
                  if (e.target.value === 'hole') holes.push(a.ref)
                  if (e.target.value === 'room') rooms.push({ area: a.ref, height: 2.7 })
                  change({
                    holes,
                    rooms,
                    flights: (floor.flights || []).filter((f) => holes.includes(f.area)),
                    ceiling: rooms.length ? floor.ceiling : null,
                  })
                }}
              >
                <option value="">Ignore</option>
                <option value="hole">Through opening</option>
                <option value="room">Room</option>
              </select>
            </label>
            {floor.holes.includes(a.ref) && <Flight area={a} {...{ floor, floors, change }} />}
            {room && (
              <Room
                area={a}
                room={room}
                update={(patch) =>
                  change({ rooms: floor.rooms.map((r) => (r === room ? { ...r, ...patch } : r)) })
                }
              />
            )}
          </div>
        )
      })}
      <div className="row">
        <h3>Perimeter walls</h3>
        <Btn
          aria-pressed={!!floor.walls}
          onClick={() =>
            change({
              roof: null,
              walls: floor.walls ? null : { height: 2.8, width: 200, material: 'Brick', openings: [] },
            })
          }
        >
          {floor.walls ? 'Remove walls and cuts' : 'Add walls'}
        </Btn>
      </div>
      {floor.walls && (
        <Walls
          walls={floor.walls}
          count={area.points.length}
          update={(patch) => change({ walls: { ...floor.walls, ...patch } })}
          wall={wall}
          choose={choose}
        />
      )}
      {['roof', 'ceiling'].map((kind) => {
        const roof = kind === 'roof'
        if (roof ? !floor.walls : !floor.rooms.length) return null
        const layer = floor[kind]
        return (
          <div className="floorCut" key={kind}>
            <div className="row wrap">
              <h3>{roof ? 'Flat roof' : 'Room ceilings'}</h3>
              <Btn
                aria-pressed={!!layer}
                onClick={() =>
                  change({
                    [kind]: layer
                      ? null
                      : roof
                        ? { thickness: 150, material: 'Concrete' }
                        : { thickness: 13, material: 'Plasterboard' },
                  })
                }
              >
                {layer ? 'Remove' : 'Add'} {kind}
              </Btn>
            </div>
            {layer && (
              <>
                <p>
                  {roof
                    ? 'Covers the full outline at wall top, without overhangs or cuts.'
                    : 'Covers each selected room above its clear height.'}
                </p>
                <Fields
                  item={layer}
                  update={(patch) => change({ [kind]: { ...layer, ...patch } })}
                  fields={{ material: kind + ' material', thickness: kind + ' thickness (mm)' }}
                />
              </>
            )}
          </div>
        )
      })}
    </>
  )
}

function Quantities({ result, baseline }) {
  const metrics = {
    gross: 'Gross slab (m²)',
    void: 'Openings (m²)',
    net: 'Net slab (m²)',
    volume: 'Slab (m³)',
    wall_area: 'Outer walls (m²)',
    ...(result.totals.partition_area || baseline?.totals.partition_area
      ? { partition_area: 'Partitions (m²)' }
      : {}),
    ...(result.totals.stair || baseline?.totals.stair ? { stair: 'Solid stairs (m³)' } : {}),
    ...(result.totals.ramp || baseline?.totals.ramp ? { ramp: 'Solid ramps (m³)' } : {}),
    doors: 'Doors',
    windows: 'Windows',
    ...(result.totals.roof || baseline?.totals.roof ? { roof: 'Flat roof (m²)' } : {}),
    ...(result.totals.ceiling || baseline?.totals.ceiling ? { ceiling: 'Ceilings (m²)' } : {}),
  }
  const compare = baseline && result !== baseline
  return (
    <div className="table">
      <table>
        <thead>
          <tr>
            <th>Measure</th>
            {result.rows.map((r) => (
              <th key={r.id}>{r.name}</th>
            ))}
            <th>Total</th>
            {compare && <th>Change vs R{baseline.rev}</th>}
          </tr>
        </thead>
        <tbody>
          {Object.entries(metrics).map(([k, name]) => (
            <tr key={k}>
              <td>{name}</td>
              {result.rows.map((r) => (
                <td key={r.id}>{num(r[k] ?? 0)}</td>
              ))}
              <td>{num(result.totals[k] ?? 0)}</td>
              {compare && <td>{num((result.totals[k] ?? 0) - (baseline.totals[k] ?? 0))}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Elevations({ result, path, request, choose }) {
  const [data, set] = useState(),
    [index, show] = useState(0),
    [error, fail] = useState(''),
    [busy, work] = useState(false)
  async function draw() {
    work(true)
    fail('')
    try {
      set(await request(path + '/' + result.rev + '/elevations'))
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  const view = data?.views[index]
  return (
    <details
      className="sectionCut"
      onToggle={(e) => {
        if (e.currentTarget.open && !data && !busy) draw()
      }}
    >
      <summary>Exterior elevations</summary>
      {busy && <p>Checking visible faces…</p>}
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
      {view && (
        <>
          <div className="row wrap">
            {data.views.map((v, i) => (
              <Btn key={v.name} aria-pressed={i === index} onClick={() => show(i)}>
                {v.name}
              </Btn>
            ))}
          </div>
          <p>
            R{data.rev} · A2 at 1:{view.scale} · World +Y is north. Windows are blue and doors are dark.
          </p>
          <img alt={view.name + ' elevation'} src={'data:image/svg+xml;base64,' + view.svg} />
          <div className="row wrap">
            <a
              download={'Elevations-R' + data.rev + '.pdf'}
              href={'data:application/pdf;base64,' + data.pdf}
            >
              Four elevations PDF
            </a>
            <a
              download={view.name + '-R' + data.rev + '.svg'}
              href={'data:image/svg+xml;base64,' + view.svg}
            >
              {view.name} SVG
            </a>
          </div>
          <p>
            Select a visible part to see it in 3D. These areas show the projected face from this
            direction. Use the workbook for pricing.
          </p>
          <div className="sectionParts">
            {Object.entries(view.parts).map(([id, area]) => (
              <Btn key={id} className="source" onClick={() => choose(id)}>
                {id} · {num(area)} m²
              </Btn>
            ))}
          </div>
        </>
      )}
    </details>
  )
}

function SectionView({ result, request, path, choose }) {
  const [axis, orient] = useState('X'),
    [at, move] = useState('')
  const [view, show] = useState(null),
    [error, fail] = useState(''),
    [busy, work] = useState(false)
  async function draw() {
    work(true)
    fail('')
    show(null)
    try {
      show(
        await request(path + '/section', { rev: result.rev, axis, at: at === '' ? null : Number(at) }),
      )
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <details className="sectionCut">
      <summary>Cut a scaled section</summary>
      <p>
        Use world coordinates. Leave the position blank to cut through the middle of the building. At a
        shared face the cut shows the positive side.
      </p>
      <div className="row wrap">
        <label>
          Cut axis
          <select
            className="fam-input"
            disabled={busy}
            value={axis}
            onChange={(e) => {
              orient(e.target.value)
              show(null)
              move('')
              fail('')
            }}
          >
            {['X', 'Y', 'Z'].map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
        </label>
        <label>
          Position (m)
          <input
            className="fam-input"
            type="number"
            step="any"
            placeholder="Midpoint"
            disabled={busy}
            value={at}
            onChange={(e) => {
              move(e.target.value)
              show(null)
              fail('')
            }}
          />
        </label>
        <Btn className="text" disabled={busy} onClick={draw}>
          {busy ? 'Cutting…' : 'Draw section'}
        </Btn>
      </div>
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
      {view && (
        <>
          <p>
            R{result.rev} · {axis} = {num(view.at)} m · Range {view.range.map(num).join(' to ')} m · A2
            at 1:{view.scale}
          </p>
          <img
            alt={view.axes + ' section at ' + axis + ' = ' + view.at + ' m'}
            src={'data:image/svg+xml;base64,' + view.svg}
          />
          <div className="row wrap">
            <a
              download={'Section-R' + result.rev + '-' + axis + '.pdf'}
              href={'data:application/pdf;base64,' + view.pdf}
            >
              Section PDF
            </a>
            <a
              download={'Section-R' + result.rev + '-' + axis + '.svg'}
              href={'data:image/svg+xml;base64,' + view.svg}
            >
              Section SVG
            </a>
          </div>
          <p>
            Select an intersected part to see it in 3D. Areas apply only to this cut. Fills show location
            only.
          </p>
          <div className="sectionParts">
            {Object.entries(view.parts).map(([id, area]) => (
              <Btn key={id} className="source" onClick={() => choose(id)}>
                {id} · {num(area)} m²
              </Btn>
            ))}
          </div>
        </>
      )}
    </details>
  )
}

function ModelView({
  locate,
  view,
  editable,
  result,
  prefix,
  active,
  select,
  part,
  pick,
  areas,
  request,
  path,
}) {
  const [single, only] = useState(false),
    [cut, uncover] = useState(false)
  const [completed, replay] = useState(null)
  const [marker, pin] = useState(null)
  const [focus, inspect] = useState(null)
  useEffect(() => {
    if (completed || !focus?.id.startsWith('L' + active + '-')) inspect(null)
  }, [active, completed])
  useEffect(() => {
    if (marker && marker.id !== part) pin(null)
  }, [part])
  useEffect(() => {
    if (!locate) return
    inspect(null)
    replay(null)
    uncover(false)
    pin(null)
  }, [locate])
  useEffect(() => {
    if (!view || view.result !== result) return
    inspect(null)
    replay(null)
    pin(null)
    pick('')
    if (view.level) select(view.level)
    if (view.single != null) only(view.single)
    if (view.cut != null) uncover(view.cut)
  }, [view])
  function choose(id, mark, restore = false) {
    if (completed && !completed.has(id)) return
    if (restore || !focus?.parts.includes(id)) inspect(null)
    pin(mark && !completed && !result.mesh ? { id, mark, restore } : null)
    pick(id)
    const owner = result.rows.find((r) => r.ids.includes(id))
    if (owner) select(Number(owner.id.slice(1)))
    if (/-(roof|ceiling)-/.test(id)) uncover(false)
  }
  const row = result.rows.find((r) => r.id === 'L' + active)
  const flights = (single ? [row] : result.rows).flatMap((r) => r.flights || [])
  const hidden = result.rows.flatMap((r) =>
    single && r !== row ? r.ids : cut ? r.ids.filter((id) => /-(roof|ceiling)-/.test(id)) : [],
  )
  if (completed) {
    for (const r of result.rows) hidden.push(...r.ids.filter((id) => !completed.has(id)))
  }
  const info = result.parts?.[part]
  const source = info?.sources.map((k) => areas.find((a) => a.ref === k)?.subject).filter(Boolean)
  return (
    <>
      <div className="row wrap modelFilters">
        <Btn aria-pressed={single} onClick={() => only(!single)}>
          {single ? 'Show all levels' : 'Show ' + row.name + ' only'}
        </Btn>
        <Btn
          aria-pressed={cut}
          onClick={() => {
            uncover(!cut)
            pick('')
          }}
        >
          {cut ? 'Show roof and ceilings' : 'Hide roof and ceilings'}
        </Btn>
      </div>
      <Scene
        scope={focus?.parts}
        clearScope={() => inspect(null)}
        marker={marker?.id === part && !completed ? marker : null}
        cameras={!result.mesh && { editable, path, request, rev: result.rev, model: result.model_hash }}
        path={result.mesh ? result : prefix}
        hidden={hidden}
        ids={part ? [part] : []}
        pick={choose}
      />
      {!completed && flights.length > 0 && (
        <details>
          <summary>Stairs and ramps · {flights.length}</summary>
          {flights.map((f) => (
            <div className="floorCut" key={f.id}>
              <strong>
                {f.id} · {Number(f.volume.toFixed(6))} m³ · {f.material}
              </strong>
              <Btn
                aria-pressed={focus === f}
                onClick={() => {
                  pick('')
                  select(Number(f.id.split('-')[0].slice(1)))
                  inspect(focus === f ? null : f)
                  document.querySelector('.buildingView .bimCanvas')?.scrollIntoView({ block: 'center' })
                }}
              >
                {focus === f ? 'Show building' : 'Inspect ' + f.kind}
              </Btn>
              <p>
                From {f.lower} · uphill {f.direction} · rise {num(f.rise)} m · run {num(f.run)} m · width{' '}
                {num(f.width)} m
              </p>
              <p>
                {f.kind === 'stair'
                  ? f.risers +
                    ' risers of ' +
                    num(f.riser * 1000) +
                    ' mm · going ' +
                    num(f.going * 1000) +
                    ' mm'
                  : 'Gradient 1 in ' + num(f.gradient)}
              </p>
              {f.rise >= f.run && (
                <p className="notice">
                  Steep flight. The rise equals or exceeds the run. Review the opening and levels before
                  use.
                </p>
              )}
              <p>
                Solid to base. Check slope, headroom, landings, guards, access and structural support
                separately.
              </p>
            </div>
          ))}
        </details>
      )}
      {!result.mesh && (
        <BuildingProgramme
          rev={result.rev}
          {...{ editable, path, request }}
          replay={(next) => {
            replay(next)
            if (next && part && !next.has(part)) pick('')
          }}
        />
      )}
      <div className="row wrap">
        <label>
          Selected part
          <select className="fam-input" value={part} onChange={(e) => choose(e.target.value)}>
            <option value="">All parts</option>
            {row.ids
              .filter((id) => !hidden.includes(id))
              .map((id) => (
                <option key={id} value={id}>
                  {id} {result.parts?.[id]?.type}
                </option>
              ))}
          </select>
        </label>
        <small>S slab · W wall · O opening fill · Green rooms</small>
      </div>
      {info && (
        <div className="floorCut">
          <strong>
            {part} · {info.material || info.type}
          </strong>
          <p>
            Local bounds {info.size.map(num).join(' × ')} m · Source {source.join(', ')}
          </p>
          {marker?.id === part && (
            <div className="row wrap">
              <small>
                Marked point · X, Y, Z ·{' '}
                {marker.mark.point.map((v) => num(Math.abs(v) < 0.0005 ? 0 : v)).join(', ')} m
              </small>
              <Btn onClick={() => pin(null)}>Clear point</Btn>
            </div>
          )}
          {info.quantities && (
            <p>
              {Object.entries(info.quantities)
                .map(([k, v]) => num(v) + (k.endsWith('m3') ? ' m³' : ' m²'))
                .join(' · ')}
            </p>
          )}
        </div>
      )}
      {!result.mesh && !completed && (
        <BuildingCosts rev={result.rev} {...{ editable, request, path, choose, areas }} />
      )}
      {!result.mesh && !completed && (
        <BuildingLoads rev={result.rev} {...{ editable, request, path, choose }} />
      )}
      {!result.mesh && !completed && (
        <BuildingReview
          rev={result.rev}
          mark={marker?.id === part ? marker.mark : null}
          {...{ request, path, editable, part, choose }}
        />
      )}
      {!result.mesh && !completed && (
        <Elevations key={'e' + result.rev} {...{ result, path, request, choose }} />
      )}
      {!result.mesh && !completed && (
        <SectionView key={result.rev} {...{ result, path, request, choose }} />
      )}
    </>
  )
}

function TypedChange({ active, part, result, busy, preview }) {
  const [message, write] = useState('')
  const kind = result.parts[part]?.type
  const selected = kind === 'door' || kind === 'window'
  const example = selected
    ? 'Increase the selected ' + kind + ' width by 50 mm'
    : 'Increase slab thickness on L' + active + ' by 25 mm'
  return (
    <details>
      <summary>Type a design change</summary>
      <p>
        Use Set … to, Increase … by or Decrease … by. Give each length in mm, cm or m. Separate up to
        eight changes with a semicolon.
      </p>
      <p>
        For a level, use slab, wall, roof or ceiling thickness, wall height or floor elevation. For a
        door or window, use width, height or offset. You can also set the window sill.
      </p>
      <fieldset disabled={busy}>
        <label>
          Change to R{result.rev}
          {selected ? ' · Selected ' + part : ''}
          <input
            className="fam-input"
            aria-label="Design change"
            maxLength={600}
            value={message}
            placeholder={example}
            onChange={(e) => write(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && message.trim()) preview(message.trim())
            }}
          />
        </label>
        <div className="row wrap">
          <Btn className="text" onClick={() => write(example)}>
            Try “{example}”
          </Btn>
          <Btn disabled={!message.trim()} onClick={() => preview(message.trim())}>
            Preview change
          </Btn>
        </div>
      </fieldset>
    </details>
  )
}

function Changes({ change }) {
  return (
    <details open>
      <summary>Dimension changes from R{change.base}</summary>
      <p>{change.request.instruction}</p>
      {change.adjustments.map((a) => (
        <p key={a.target + a.dimension}>
          <strong>{a.target}</strong> · {a.dimension} · {a.before} → {a.after} {a.unit}
        </p>
      ))}
    </details>
  )
}

function Editor({ controls, initial, pack, path, request, readFile }) {
  const [head, setHead] = useState(initial.current),
    [history, setHistory] = useState(initial.history)
  const [impact, setImpact] = useState(null)
  const [mode, setMode] = useState(initial.current ? 'model' : 'levels')
  const [chat, showChat] = useState(true)
  const [focus, setFocus] = useState(false)
  const [tools, toggleTools] = useState(false)
  const compact = useCompact()
  const fullView = mode === 'model' && focus
  const [phoneChat, setPhoneChat] = useState(null)
  const toolScreen = compact && mode !== 'model'
  const showConversation =
    !fullView && (toolScreen ? phoneChat === mode : chat) && !(compact && tools && mode === 'model')
  function toggleChat() {
    setFocus(false)
    toggleTools(false)
    if (toolScreen) setPhoneChat(showConversation ? null : mode)
    else showChat(!showConversation)
  }
  function navigate(next) {
    setFocus(false)
    toggleTools(false)
    setPhoneChat(null)
    setMode(next)
  }
  const [locate, reveal] = useState(null)
  const [view, changeView] = useState(null)
  const [schemeHost, setSchemeHost] = useState(null)
  const [sheet, setSheet] = useState(null)
  function openSheet(next) {
    setSheet(next)
    setMode('drawings')
  }
  async function drawings() {
    try {
      work(true)
      fail('')
      openSheet(await request(path + '/' + result.rev + '/plans'))
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  const areas = initial.areas
  const first = areas.slice().sort((a, b) => b.value - a.value)[0]
  const [floors, setFloors] = useState(
    head?.floors || [
      {
        id: 1,
        name: 'Entry',
        outline: first.ref,
        holes: [],
        rooms: [],
        top: 0,
        thickness: 150,
        material: 'Concrete',
        x: 0,
        y: 0,
        angle: 0,
        walls: null,
      },
    ],
  )
  const [active, select] = useState(floors[0].id)
  const [result, show] = useState(head),
    [part, pick] = useState('')
  const [busy, work] = useState(false),
    [error, fail] = useState('')
  const floor = floors.find((f) => f.id === active)
  const rev = head?.rev || 0
  const prefix = result && '/api/' + path + '/' + result.rev + '/'
  function edit(next) {
    setImpact(null)
    setFloors(next)
    show(null)
    pick('')
    fail('')
  }
  function duplicate() {
    const id = Math.max(...floors.map((f) => f.id), ...(head?.floors || []).map((f) => f.id)) + 1
    edit([
      ...floors,
      {
        ...floor,
        ...(floor.flights ? { flights: [] } : {}),
        id,
        name: 'Level ' + id,
        top: Number(
          (
            Math.max(
              ...floors.map(
                (f) => Number(f.top) + (f.walls?.height || 2.85) + (f.roof?.thickness || 0) / 1000,
              ),
            ) +
            Number(floor.thickness) / 1000
          ).toFixed(6),
        ),
      },
    ])
    select(id)
  }
  async function run(action, version, option, fromChat = false) {
    work(true)
    fail('')
    try {
      setImpact(null)
      const checked = action === 'save' || action === 'impact'
      const change =
        action === 'preview' && version
          ? option?.change || { instruction: version, part: part || null }
          : checked
            ? result.change?.request
            : null
      const data =
        action === 'reopen'
          ? await request(path + '/reopen', { name: version, rev })
          : action === 'open'
            ? await request(path + '/' + version + '/state')
            : await request(path + '/' + action, {
                rev,
                ...(change ? { change } : { floors }),
                ...(checked ? { checksum: result.checksum } : {}),
                ...(action === 'save' && version ? { impact: version } : {}),
              })
      if (option && data.model_hash !== option.model)
        throw new Error('The model changed. Compare the dimensions again.')
      if (action === 'impact') {
        setImpact(data)
        return data
      }
      if (action === 'save') {
        setHead(data)
        setHistory([{ rev: data.rev, totals: data.totals }, ...history])
      }
      if (action === 'open') select(data.floors[0].id)
      if (action === 'reopen') {
        const different = data.floors.find(
          (f) => JSON.stringify(f) !== JSON.stringify(head.floors.find((base) => base.id === f.id)),
        )
        select((different || data.floors[0]).id)
      }
      if (data.mesh && data.change) select(Number(data.change.adjustments[0].level.slice(1)))
      setFloors(data.floors)
      show(action === 'open' && data.rev === rev ? head : data)
      const adjustment = data.mesh && data.change?.adjustments[0]
      const target =
        adjustment?.dimension === 'slab thickness'
          ? data.rows
              .find((row) => row.id === adjustment.level)
              ?.ids.find((id) => data.parts[id]?.type === 'slab')
          : adjustment?.target
      pick(fromChat && target && data.parts[target] ? target : '')
      if (fromChat || action === 'reopen' || action === 'open') setMode('model')
      return data
    } catch (e) {
      if (fromChat) throw e
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <div className="fam-shell officeShell" data-rail="">
      <ViewRail
        label="Building workspace"
        current={mode}
        views={[
          {
            id: 'model',
            icon: Box,
            title: result ? '3D model' : 'Preview changes',
            disabled: busy,
            open: () => {
              navigate('model')
              if (!result) run('preview')
            },
          },
          {
            id: 'drawings',
            icon: Files,
            title: 'Drawings',
            disabled: busy || !result || !!result.mesh,
            open: () => {
              setFocus(false)
              toggleTools(false)
              drawings()
            },
          },
          {
            id: 'levels',
            icon: Layers,
            title: 'Edit levels',
            disabled: busy,
            open: () => navigate('levels'),
          },
          {
            id: 'tools',
            icon: SlidersHorizontal,
            title: 'Project tools',
            disabled: busy,
            open: () => navigate('tools'),
          },
        ]}
      />
      <div
        className="fam-main studio"
        data-full=""
        data-focus={fullView || undefined}
        data-tools={tools || undefined}
      >
        {controls &&
          createPortal(
            <>
              <Btn
                label={showConversation ? 'Hide project chat' : 'Show chat'}
                icon={MessageSquare}
                aria-pressed={showConversation}
                onClick={toggleChat}
              />
              {mode === 'model' && (
                <>
                  <Btn
                    label={fullView ? 'Restore panels' : 'Hide all panels'}
                    icon={fullView ? Minimize2 : Maximize2}
                    onClick={() => setFocus(!fullView)}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape') setFocus(false)
                    }}
                  />
                  {compact && (
                    <Btn
                      label="Model controls"
                      icon={SlidersHorizontal}
                      aria-pressed={!fullView && tools}
                      onClick={() => {
                        setFocus(false)
                        toggleTools(fullView || !tools)
                      }}
                    />
                  )}
                </>
              )}
            </>,
            controls,
          )}
        <BuildingChat
          {...{ head, result, path, request, part, busy, run, impact, schemeHost }}
          openSource={(source) => openSheet({ source })}
          changeView={changeView}
          openPlans={(pages) => openSheet({ pages })}
          showModel={() => setMode('model')}
          level={'L' + active}
          hidden={!showConversation}
          collapse={toggleChat}
          choose={(id) => {
            pick(id)
            reveal({ id })
            const row = result?.rows.find((r) => r.ids.includes(id))
            if (row) select(Number(row.id.slice(1)))
            setMode('model')
          }}
        />
        <div className="building" data-mode={mode}>
          <div className="schemeSwitcher" ref={setSchemeHost} />
          {mode === 'drawings' && (
            <BuildingSheets
              key={sheet.source?.ref || 'plans'}
              sheet={sheet}
              path={path}
              rev={result?.rev}
            />
          )}
          <section className="results rateEditor">
            <div className="row wrap">
              <h2>Building model</h2>
              {history.length > 0 && (
                <select
                  className="fam-input"
                  aria-label="Building revision"
                  disabled={busy}
                  value={!result || result.mesh ? '' : result.rev}
                  onChange={(e) => run('open', e.target.value)}
                >
                  <option value="" disabled>
                    Unsaved changes
                  </option>
                  {history.map((h) => (
                    <option key={h.rev} value={h.rev}>
                      R{h.rev} · {num(h.totals.volume)} m³ {h.rev === rev ? '· current' : ''}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <p>
              Check all entered values. Heights, materials and placement are assumptions. Only the
              selected outlines come from drawings.
            </p>
            <fieldset disabled={busy}>
              <div className="row wrap">
                {floors.map((f) => (
                  <Btn
                    key={f.id}
                    aria-pressed={f === floor}
                    onClick={() => {
                      select(f.id)
                      pick('')
                    }}
                  >
                    {f.name || 'L' + f.id}
                  </Btn>
                ))}
                <Btn icon={Copy} disabled={floors.length >= 40} onClick={duplicate}>
                  Copy level
                </Btn>
                {floors.length > 1 && (
                  <Btn
                    icon={Trash2}
                    label="Delete level"
                    onClick={() => {
                      const next = floors.filter((f) => f !== floor)
                      edit(next)
                      select(next[0].id)
                    }}
                  />
                )}
              </div>
              <Floor
                key={active}
                {...{ floor, floors, areas, pack }}
                change={(patch) => edit(floors.map((f) => (f === floor ? { ...f, ...patch } : f)))}
              />
            </fieldset>
          </section>
          <section className="results buildingView">
            <div className="row wrap modelTitle" data-old={!!result && !result.mesh && result !== head}>
              <h2>
                {!result
                  ? 'Unsaved model'
                  : result.mesh
                    ? 'Preview · R' + result.rev
                    : 'Saved · R' + result.rev}
              </h2>
              <div className="row wrap">
                {head && result !== head && (
                  <Btn disabled={busy} onClick={() => run('open', rev)}>
                    Load current
                  </Btn>
                )}
                {result?.mesh && head && (
                  <Btn disabled={busy} onClick={() => run('impact')}>
                    Check cost and dates
                  </Btn>
                )}
                {result !== head || !head ? (
                  <Btn
                    className={impact ? '' : 'primary'}
                    icon={Plus}
                    disabled={busy}
                    onClick={() => run(result?.mesh ? 'save' : 'preview')}
                  >
                    {busy
                      ? 'Checking…'
                      : result?.mesh
                        ? 'Save R' + (rev + 1) + (head ? ' model only' : '')
                        : result
                          ? 'Preview restore'
                          : 'Preview model'}
                  </Btn>
                ) : null}
              </div>
            </div>
            {error && (
              <p role="alert" className="notice">
                {error}
              </p>
            )}
            {!result ? (
              <p>
                Preview to check physical overlaps, review the 3D model and calculate quantities. Nothing
                is saved until you select Save.
              </p>
            ) : (
              <>
                {head === result && (
                  <TypedChange
                    key={'edit-' + rev}
                    {...{ active, part, result, busy }}
                    preview={(text) => run('preview', text)}
                  />
                )}
                {impact && (
                  <BuildingImpact
                    report={impact}
                    busy={busy}
                    save={() => run('save', impact.checksum)}
                  />
                )}
                {result.impact && <BuildingImpact report={result.impact} />}
                {result.change && <Changes change={result.change} />}
                {head && (
                  <BuildingOptions
                    key={result.mesh ? head.rev : result.rev}
                    {...{ result, head, request, path, busy, work }}
                    open={(name) => run('reopen', name)}
                  />
                )}
                <ModelView
                  key={prefix + (result.mesh ? 'preview' : 'saved')}
                  editable={head === result}
                  {...{ result, prefix, active, select, part, pick, areas, request, path, locate, view }}
                />
                <Quantities result={result} baseline={head} />
                {!result.mesh && (
                  <div className="row wrap">
                    {Object.entries({
                      'plans.pdf': 'Plans and schedules',
                      'model.ifc': 'IFC',
                      'model.glb': '3D model',
                      'quantities.xlsx': 'quantity workbook',
                      'review.zip': 'Review archive',
                    }).map(([key, title]) => (
                      <a download key={key} href={prefix + key}>
                        {title}
                      </a>
                    ))}
                  </div>
                )}
                {!result.mesh && (
                  <div className="floorCut">
                    <BuildingDownload path={path} rev={result.rev} request={request} />
                    <p>
                      Internal draft with the model, drawings and latest saved studies for R{result.rev}.
                      Includes reviewer names and notes. Site progress uses the planned finish date. Use
                      only one full workbook.
                    </p>
                  </div>
                )}
                {head === result && (
                  <details>
                    <summary>Update an earlier priced workbook</summary>
                    <p>
                      Use separate headings for extra items. Codes starting with L. belong to this
                      building. Check rates even if dimensions or quantities have changed.
                    </p>
                    <ScheduleReview
                      study={{ id: pack.id.slice(0, 8), rev }}
                      busy={busy}
                      review={async (file, done) => {
                        work(true)
                        fail('')
                        try {
                          if (file.size > 2000000) throw new Error('Use a workbook up to 2 MB')
                          done(
                            await request(path + '/schedule', { rev, workbook: await readFile(file) }),
                          )
                        } catch (e) {
                          fail(e.message)
                        } finally {
                          work(false)
                        }
                      }}
                    />
                  </details>
                )}
                <p>
                  Review only. Supports and gaps between levels need separate checks. Wall area counts
                  one net face. Door and window solids show location only. Price the net model once. Do
                  not add the original takeoff again.
                </p>
              </>
            )}
          </section>
        </div>
      </div>
    </div>
  )
}

export function Building({ controls, pack, request, back, readFile }) {
  const path = 'packs/' + pack.id + '/building'
  const [initial, load] = useState(),
    [error, fail] = useState('')
  useEffect(() => {
    request(path)
      .then(load)
      .catch((e) => fail(e.message))
  }, [path])
  if (error)
    return (
      <p role="alert" className="notice">
        {error}
      </p>
    )
  if (!initial) return <p>Checking measurements…</p>
  if (initial.current?.floors.some((f) => !initial.areas.some((a) => a.ref === f.outline)))
    return (
      <p role="alert" className="notice">
        A saved outline is missing. Check the source records before editing.
      </p>
    )
  if (!initial.areas.length)
    return (
      <div className="packSummary">
        <h2>Build from a measured plan</h2>
        <p>
          Open a vector drawing and select Measure PDF. Check its scale, then save a closed floor area.
          Include openings and rooms in the same measurement set.
        </p>
        <Btn onClick={back}>Find a drawing</Btn>
      </div>
    )
  return <Editor {...{ controls, path, initial, pack, request, readFile }} />
}
