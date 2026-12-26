import { test } from 'node:test'
import assert from 'node:assert/strict'
import * as T from 'three'
import { cutPlane, firstVisible, measurePoint, span } from './src/inspect.js'

const slab = new T.Mesh(new T.BoxGeometry(30, 20, 0.15), new T.MeshBasicMaterial({ side: T.DoubleSide }))
slab.position.set(15, 10, -0.075)
slab.userData.id = 'slab'
slab.updateMatrixWorld()
const camera = new T.OrthographicCamera(-20, 20, 15, -15, 0.001, 100)
camera.position.set(15, 10, 40)
camera.lookAt(15, 10, 0)
camera.updateMatrixWorld()
function hits(x, y) {
  const ray = new T.Raycaster(new T.Vector3(x, y, 40), new T.Vector3(0, 0, -1))
  return ray.intersectObject(slab)
}
function point(x, y, snap = true, plane = null) {
  return measurePoint(firstVisible(hits(x, y), plane), plane, camera, 800, 600, snap)
}

test('transformed slab vertices, exact distances and free surface picking', () => {
  const a = point(0.1, 0.1),
    b = point(29.9, 0.1),
    c = point(29.9, 19.9)
  assert.equal(a.corner, true)
  assert.equal(a.id, 'slab')
  assert.equal(span([a, b]).length, 30)
  assert.deepEqual(span([b, c]).offsets, [0, 20, 0])
  assert.equal(span([a, c]).length, Math.hypot(30, 20))
  assert.equal(span([a]), null)
  assert.equal(point(0.1, 0.1, false).corner, false)
  assert.equal(point(15, 10).corner, false)
})
test('reverse cuts and never snap across a cut', () => {
  const forward = cutPlane({ axis: 0, position: 15 })
  const back = cutPlane({ axis: 0, position: 15, reverse: true })
  assert.equal(firstVisible(hits(20, 10), forward), undefined)
  assert.ok(firstVisible(hits(20, 10), back))
  assert.ok(firstVisible(hits(15, 10), forward))
  assert.equal(point(0.1, 0.1, true, cutPlane({ axis: 0, position: 0.05, reverse: true })).corner, false)
  assert.equal(cutPlane({ axis: null }), null)
})
test('intersections retain depth after hiding a nearer surface', () => {
  const clipped = firstVisible(hits(10, 12), cutPlane({ axis: 2, position: -0.075 }))
  assert.ok(Math.abs(clipped.point.z + 0.15) < 1e-7)
  assert.deepEqual(span([{ xyz: [-6, 0, 0] }, { xyz: [-3, 4, -12] }]), {
    length: 13,
    offsets: [3, 4, -12],
  })
})
