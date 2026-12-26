import { Spherical, Vector3 } from 'three'

function offset(view) {
  return new Vector3(...view.eye).sub(new Vector3(...view.target))
}

export function orbit(view) {
  const axis = new Vector3(0, 1, 0)
  return [0, 1, 2, 3, 4].map((i) =>
    i === 0 || i === 4
      ? view
      : {
          target: view.target,
          eye: offset(view)
            .applyAxisAngle(axis, (i * Math.PI) / 2)
            .add(new Vector3(...view.target))
            .toArray(),
        },
  )
}

// Interpolate in orbit coordinates. Opposite views never pass through the target.
export function viewAt(views, step) {
  const cursor = Math.max(0, Math.min(step, views.length - 1))
  const i = Math.floor(cursor),
    f = cursor - i
  if (f === 0) return views[i]
  const a = views[i],
    b = views[i + 1]
  const from = new Spherical().setFromVector3(offset(a))
  const to = new Spherical().setFromVector3(offset(b))
  const angle = to.theta - from.theta
  const t = f * f * (3 - 2 * f)
  const target = new Vector3(...a.target).lerp(new Vector3(...b.target), t)
  const eye = new Vector3()
    .setFromSphericalCoords(
      from.radius * (to.radius / from.radius) ** t,
      from.phi + (to.phi - from.phi) * t,
      from.theta + Math.atan2(Math.sin(angle), Math.cos(angle)) * t,
    )
    .add(target)
  return { eye: eye.toArray(), target: target.toArray() }
}
