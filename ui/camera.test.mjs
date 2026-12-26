import { test } from 'node:test'
import assert from 'node:assert/strict'
import { orbit, viewAt } from './src/camera.js'

const view = { eye: [14, 10, -4], target: [10, 7, -4] }
const radius = (v) => Math.hypot(...v.eye.map((x, i) => x - v.target[i]))
test('all four orbit legs maintain target, radius, height and exact endpoints', () => {
  const views = orbit(view)
  assert.deepEqual(views.at(-1), view)
  for (let i = 0; i <= 400; i++) {
    const x = viewAt(views, i / 100)
    assert.ok(Math.abs(radius(x) - 5) < 1e-9)
    assert.ok(Math.abs(x.eye[1] - 10) < 1e-9)
    assert.deepEqual(x.target, view.target)
  }
  assert.deepEqual(viewAt(views, 2), views[2])
  assert.ok(Math.abs(views[1].eye[2] + 8) < 1e-9)
})
test('opposite and wraparound camera positions avoid a zero radius and use short arc', () => {
  const target = [0, 0, 0]
  const a = { eye: [0, 0, 1], target },
    b = { eye: [0, 0, -9], target }
  const mid = viewAt([a, b], 0.5)
  assert.ok(Math.abs(radius(mid) - 3) < 1e-9)
  assert.ok(Math.abs(mid.eye[2]) < 1e-9)
  const back = viewAt(
    [
      { eye: [1, 0, -10], target },
      { eye: [-1, 0, -10], target },
    ],
    0.5,
  )
  assert.ok(back.eye[2] < -10)
  assert.deepEqual(viewAt([a], 1), a)
  assert.deepEqual(viewAt([a, b], -1), a)
  assert.deepEqual(viewAt([a, b], 2), b)
  assert.deepEqual(viewAt([view, a], 0.5).target, [5, 3.5, -2])
})
