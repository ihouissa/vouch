import { Pair, num, title } from './views'

export const padFields = {
  unit_weight: 'Concrete unit weight (kN/m³)',
  additional_load: 'Other centred load per pad (kN)',
  pressure_limit: 'Trial pressure limit (kPa, optional)',
}

export function PadInputs({ model, inputs, update, busy }) {
  const p = model.params
  const pad = model.elements.find((e) => e.type === 'footing')
  if (!pad || model.analysis.status !== 'calculated')
    return <p className="notice">The drawing set must define a gravity frame and column pads.</p>
  return (
    <>
      <p>
        One gravity frame on two separate pads. Other loads must act at the pad centre. Enter zero if
        none apply.
      </p>
      <Pair label="Transverse width">{num(p.pad_width)} m</Pair>
      <Pair label="Length">{num(p.pad_length)} m</Pair>
      <Pair label="Depth">{num(p.pad_depth)} m</Pair>
      <Pair label="Base lever">{num(-pad.origin[2])} m</Pair>
      <Pair label="Rafter load">{num(p.line_load / 1000)} kN/m</Pair>
      {Object.entries(padFields).map(([name, label]) => (
        <label key={name}>
          {label}
          <input
            className="fam-input"
            type="number"
            step="any"
            min="0"
            value={inputs[name] ?? ''}
            disabled={busy}
            onChange={(e) => update({ [name]: e.target.value })}
          />
        </label>
      ))}
    </>
  )
}

function Strip({ base, width, limit }) {
  const b = base.bearing
  if (b.status === 'blocked') return <div className="notice">{b.reason}. Pressure unavailable.</div>
  const { constant_Pa: c, x_Pa_per_m: slope } = b.pressure_coefficients
  const edge = width / 2
  const top = b.max_pressure_Pa
  const x = (v) => 24 + (272 * (v + edge)) / width
  const y = (v) => 118 - (88 * v) / top
  const coordinates = [-edge, edge]
  const zero = -c / slope
  if (zero > -edge && zero < edge) coordinates.splice(1, 0, zero)
  const profile = coordinates.map((v) => [x(v), y(Math.max(0, c + slope * v))].join(',')).join(' ')
  const load = x(base.transverse_eccentricity_m)
  return (
    <>
      <svg
        className="strip"
        role="img"
        aria-label={'Pressure across the footing, peak ' + num(top / 1000) + ' kPa'}
        viewBox="0 0 320 150"
      >
        <polygon points={'24,118 ' + profile + ' 296,118'} fill="var(--tint)" />
        <polyline points={profile} stroke="var(--action)" fill="none" strokeWidth="2" />
        <line x1="24" x2="296" y1="118" y2="118" stroke="var(--muted)" />
        <line
          x1={load}
          x2={load}
          y1="21"
          y2="118"
          stroke="var(--scene-selected)"
          strokeWidth="2"
          strokeDasharray="4 3"
        />
        <text x={load} y="16" textAnchor="middle">
          Load
        </text>
        <text x="24" y="138">
          South
        </text>
        <text x="296" y="138" textAnchor="end">
          North
        </text>
      </svg>
      <Pair label="Contact">
        {title(b.contact)} · {num(b.contact_fraction * 100)}%
      </Pair>
      <Pair label="Peak pressure">{num(top / 1000)} kPa</Pair>
      <Pair label="Minimum">{num(b.min_pressure_Pa / 1000)} kPa</Pair>
      <Pair label="Contact area">{num(b.contact_area_m2)} m²</Pair>
      {limit != null && (
        <>
          <Pair label="Trial limit">{num(limit)} kPa</Pair>
          <Pair label="Peak / limit">{num(b.criterion_ratio * 100)}%</Pair>
          {b.criterion_ratio > 1 && (
            <p className="notice">Peak pressure exceeds the supplied trial limit.</p>
          )}
        </>
      )}
    </>
  )
}

export function PadResults({ record: r }) {
  return (
    <>
      <p>
        One transverse frame · {r.size.map(num).join(' × ')} m pads · {num(r.weight)} kN self-weight per
        pad · {num(r.height)} m to bearing surface
      </p>
      <div className="pads">
        {Object.entries(r.values).map(([id, base]) => (
          <div key={id}>
            <h3>{id === 'left_base' ? 'South' : 'North'} footing</h3>
            <Pair label="Downward load">{num(base.downward_N / 1000)} kN</Pair>
            <Pair label="Transverse force">{num(base.transverse_force_N / 1000)} kN</Pair>
            <Pair label="Offset to north">{num(base.transverse_eccentricity_m * 1000)} mm</Pair>
            <Strip base={base} width={r.size[0]} limit={r.inputs.pressure_limit} />
          </div>
        ))}
      </div>
      <p>
        Blue shows the contact pressure across each pad. Orange marks the resultant load. The pressure
        falls to zero where contact is lost.
      </p>
    </>
  )
}
