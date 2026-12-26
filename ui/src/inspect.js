import * as T from 'three'

export function cutPlane({ axis, position, reverse }) {
  if (axis == null) return null
  const normal = new T.Vector3().setComponent(axis, reverse ? 1 : -1)
  return new T.Plane(normal, reverse ? -position : position)
}

export function firstVisible(intersections, plane) {
  return intersections.find((hit) => !plane || plane.distanceToPoint(hit.point) >= -1e-8)
}

// Snap to a vertex on the picked triangle only. A nearby hidden face must
// never pull the measurement through the slab.
export function measurePoint(hit, plane, camera, width, height, snap) {
  const { object, point, face } = hit
  let target = point,
    best = 14,
    corner = false
  if (snap) {
    const cursor = point.clone().project(camera)
    for (const index of [face.a, face.b, face.c]) {
      const vertex = new T.Vector3()
        .fromBufferAttribute(object.geometry.attributes.position, index)
        .applyMatrix4(object.matrixWorld)
      if (plane && plane.distanceToPoint(vertex) < -1e-8) continue
      const screen = vertex.clone().project(camera)
      const delta = Math.hypot(((screen.x - cursor.x) * width) / 2, ((screen.y - cursor.y) * height) / 2)
      if (delta < best) {
        target = vertex
        best = delta
        corner = true
      }
    }
  }
  return { id: object.userData.id, xyz: target.toArray(), corner }
}

export function span(points) {
  if (points.length !== 2) return null
  const offsets = points[1].xyz.map((v, i) => v - points[0].xyz[i])
  return { offsets, length: Math.hypot(...offsets) }
}
