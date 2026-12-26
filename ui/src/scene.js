import { watchTheme } from './appearance'
import * as T from 'three'
import { cutPlane, firstVisible, measurePoint, span } from './inspect'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'

const vector = (a) => new T.Vector3(...a)

function solid(e) {
  const [x, y, z] = e.size
  let g
  if (e.profile) {
    const shape = new T.Shape(e.profile.map((p) => new T.Vector2(...p)))
    g = new T.ExtrudeGeometry(shape, { depth: z, bevelEnabled: false })
  } else if (e.cylinder) {
    g = new T.CylinderGeometry(x / 2, x / 2, z, 24).rotateX(Math.PI / 2).translate(x / 2, y / 2, z / 2)
  } else {
    g = new T.BoxGeometry(x, y, z).translate(x / 2, y / 2, z / 2)
  }
  return g.applyMatrix4(new T.Matrix4().makeBasis(...e.axes.map(vector)).setPosition(...e.origin))
}

// Work in the source model's Z-up coordinate system, including datum offsets.
export function createScene(host, model, onPick, baseline) {
  let { params: p, bounds: b } = model
  const maxLength = Math.max(p.length, baseline?.params.length || 0)
  const maxWidth = Math.max(p.width, baseline?.params.width || 0)
  const maxHeight = Math.max(
    ...[model, baseline]
      .filter(Boolean)
      .map(
        ({ params: v }) => (v.height || 0) + (v.width / 2) * Math.tan(((v.pitch || 0) * Math.PI) / 180),
      ),
  )
  const scale = Math.max(maxLength, maxWidth, maxHeight)
  const center = vector([b.east - maxLength / 2, maxWidth / 2, maxHeight * 0.42])
  const css = getComputedStyle(host)
  const colour = (key) => css.getPropertyValue('--scene-' + key).trim()
  const renderer = new T.WebGLRenderer({ antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = T.PCFShadowMap
  const canvas = renderer.domElement
  host.prepend(canvas)
  const scene = new T.Scene()
  const camera = new T.OrthographicCamera(-1, 1, 1, -1, 0.001, scale * 40)
  camera.up.set(0, 0, 1)
  const controls = new OrbitControls(camera, canvas)
  controls.minZoom = 0.25
  controls.maxZoom = 80
  controls.maxPolarAngle = Math.PI * 0.95
  controls.zoomToCursor = true
  const light = new T.DirectionalLight(0xffffff, 2.05)
  light.position.copy(center).addScaledVector(vector([-1, -0.6, 2]), scale)
  light.target.position.copy(center)
  light.castShadow = true
  light.shadow.mapSize.set(2048, 2048)
  light.shadow.normalBias = scale * 0.00055
  Object.assign(light.shadow.camera, {
    left: -scale,
    right: scale,
    bottom: -scale,
    top: scale,
    near: 0.01,
    far: scale * 6,
  })
  scene.add(light, light.target, new T.HemisphereLight(0xffffff, 0xc5d0df, 1.85))
  const gridSize = 10 ** Math.floor(Math.log10(scale / 10))
  const grid = new T.GridHelper(gridSize * 400, 400, colour('grid'), colour('grid'))
  grid.rotation.x = Math.PI / 2
  grid.position.set(center.x, center.y, -p.thickness - 0.02)
  grid.material.transparent = true
  grid.material.opacity = 0.32
  scene.add(grid)
  const floor = new T.Mesh(
    new T.PlaneGeometry(12 * scale, 12 * scale),
    new T.ShadowMaterial({ opacity: 0.15, color: colour('edge'), side: T.FrontSide }),
  )
  floor.position.set(center.x, center.y, -p.thickness - (p.pad_depth || 0) - 0.02)
  floor.receiveShadow = true
  scene.add(floor)
  const objects = [model, baseline].filter(Boolean).flatMap((source, index) =>
    source.elements.map((e) => {
      const mesh = new T.Mesh(solid(e), new T.MeshStandardMaterial({ roughness: 0.86 }))
      mesh.userData = e
      mesh.isBaseline = index === 1
      mesh.castShadow = mesh.receiveShadow = true
      const edge = new T.LineSegments(
        new T.EdgesGeometry(mesh.geometry, 20),
        new T.LineBasicMaterial({ color: colour('edge'), transparent: true, opacity: 0.5 }),
      )
      mesh.add(edge)
      scene.add(mesh)
      return mesh
    }),
  )
  const bounds = new T.Box3()
  objects.forEach((mesh) => bounds.expandByObject(mesh))
  let plane = null,
    inspection = null
  renderer.localClippingEnabled = true
  const markers = host.querySelector('.markers')
  const dim = host.querySelector('.dimensions')
  const axes = host.querySelector('.axes')
  const fmt = (n) => Number(n.toFixed(3)) + ' m'
  function render() {
    const w = host.clientWidth,
      h = host.clientHeight
    if (!w || !h) return
    renderer.render(scene, camera)
    function point(v) {
      const { x, y } = vector(v).project(camera)
      return [((x + 1) * w) / 2, ((1 - y) * h) / 2]
    }
    const anchors = (inspection?.points || []).map((p) => point(p.xyz))
    let markup = anchors.map(([u, v]) => `<circle cx="${u}" cy="${v}" r="5"/>`).join('')
    if (anchors.length === 2) {
      const [[x, y], [u, v]] = anchors
      const label = fmt(span(inspection.points).length)
      markup += `<path d="M${x},${y}L${u},${v}"/><g transform="translate(${(x + u) / 2} ${(y + v) / 2})"><rect x="-45" y="-11" width="90" height="22" rx="4"/><text y="4">${label}</text></g>`
    }
    markers.innerHTML = markup
    function measure(a, b, delta, label) {
      const [u, v] = point(a),
        [r, s] = point(b)
      const [x, y] = point(a.map((n, i) => n + delta[i])),
        [X, Y] = point(b.map((n, i) => n + delta[i]))
      if (Math.hypot(x - X, y - Y) < 65) return ''
      const angle = (Math.atan2(Y - y, X - x) * 180) / Math.PI
      const tilt = Math.abs(angle) > 90 ? angle + 180 : angle
      const half = label.length * 3.8 + 6
      return `<path d="M${u},${v}L${x},${y}L${X},${Y}L${r},${s}"/>
      <circle cx="${x}" cy="${y}" r="2"/><circle cx="${X}" cy="${Y}" r="2"/>
      <g transform="translate(${(x + X) / 2} ${(y + Y) / 2}) rotate(${tilt})">
      <rect x="${-half}" y="-10" width="${half * 2}" height="20" rx="4"/>
      <text y="4">${label}</text></g>`
    }
    const d = scale * 0.095,
      x = camera.position.x < center.x ? b.west : b.east,
      y = camera.position.y < center.y ? 0 : p.width
    dim.innerHTML =
      measure([b.west, y, 0], [b.east, y, 0], [0, y ? d : -d, 0], fmt(p.length)) +
      measure([x, 0, 0], [x, p.width, 0], [x === b.west ? -d : d, 0, 0], fmt(p.width))
    axes.innerHTML = ['X', 'Y', 'Z']
      .map((axis, i) => {
        const a = new T.Vector3().setComponent(i, 1).transformDirection(camera.matrixWorldInverse)
        return `<g class="axis${i}"><path d="M0 0L${a.x * 23} ${-a.y * 23}"/><text x="${a.x * 33}" y="${-a.y * 33 + 4}">${axis}</text></g>`
      })
      .join('')
  }
  function resize() {
    const w = host.clientWidth,
      h = host.clientHeight
    if (!w || !h) return
    const unit = Math.max((1.68 * scale) / w, (1.18 * scale) / h)
    Object.assign(camera, {
      left: (-unit * w) / 2,
      right: (unit * w) / 2,
      top: (unit * h) / 2,
      bottom: (-unit * h) / 2,
    })
    camera.updateProjectionMatrix()
    renderer.setSize(w, h)
    render()
  }
  function view(mode) {
    if (typeof mode === 'number') {
      camera.zoom = T.MathUtils.clamp(camera.zoom * mode, controls.minZoom, controls.maxZoom)
    } else {
      const direction =
        mode === 'top' ? [0, -0.0001, 1] : mode === 'end' ? [1, 0, 0] : [0.82, -1.32, 0.82]
      camera.position.copy(center).addScaledVector(vector(direction).normalize(), scale * 3)
      camera.zoom = 1
      controls.target.copy(center)
    }
    camera.updateProjectionMatrix()
    controls.update()
    render()
  }
  function update({ selected, envelope, visible, added, dimensions, original, inspect }) {
    inspection = inspect
    plane = cutPlane(inspect)
    const planes = plane ? [plane] : null
    canvas.style.cursor = inspect.measuring ? 'crosshair' : ''
    const source = original ? baseline : model
    p = source.params
    b = source.bounds
    dim.style.display = dimensions && !inspect.measuring ? '' : 'none'
    for (const mesh of objects) {
      const e = mesh.userData
      const skin = e.type === 'wall' || e.type === 'roof'
      const active = e.id === selected
      mesh.visible =
        mesh.isBaseline === !!original &&
        (visible ? visible.has(e.id) : !inspect.hidden.includes(e.type) && (active || envelope || !skin))
      mesh.material.clippingPlanes = planes
      mesh.material.clipShadows = !!plane
      mesh.material.side = plane ? T.DoubleSide : T.FrontSide
      mesh.children[0].material.clippingPlanes = planes
      mesh.palette = active ? 'selected' : added?.includes(e.id) ? 'added' : e.type
      mesh.material.color.set(colour(mesh.palette))
      mesh.material.transparent = skin && !active
      mesh.material.opacity = mesh.material.transparent ? 0.6 : 1
      mesh.material.depthWrite = !mesh.material.transparent
      mesh.castShadow = !mesh.material.transparent
    }
    render()
  }
  let down
  canvas.onpointerdown = (e) => {
    down = [e.clientX, e.clientY]
  }
  canvas.onpointerup = (e) => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) return
    const rect = canvas.getBoundingClientRect()
    const ray = new T.Raycaster()
    ray.setFromCamera(
      {
        x: ((e.clientX - rect.left) * 2) / rect.width - 1,
        y: 1 - ((e.clientY - rect.top) * 2) / rect.height,
      },
      camera,
    )
    const hit = firstVisible(
      ray.intersectObjects(
        objects.filter((m) => m.visible),
        false,
      ),
      plane,
    )
    if (inspection?.measuring) {
      if (hit)
        inspection.onPoint(measurePoint(hit, plane, camera, rect.width, rect.height, inspection.snap))
    } else onPick(hit?.object.userData.id)
  }
  const stopTheme = watchTheme(() => {
    const colors = grid.geometry.getAttribute('color')
    const gridInk = new T.Color(colour('grid'))
    for (let i = 0; i < colors.count; i++) colors.setXYZ(i, gridInk.r, gridInk.g, gridInk.b)
    colors.needsUpdate = true
    floor.material.color.set(colour('edge'))
    for (const mesh of objects) {
      mesh.children[0].material.color.set(colour('edge'))
      if (mesh.palette) mesh.material.color.set(colour(mesh.palette))
    }
    render()
  })
  const observer = new ResizeObserver(resize)
  observer.observe(host)
  controls.addEventListener('change', render)
  view()
  resize()
  return {
    view,
    bounds,
    update,
    dispose() {
      stopTheme()
      observer.disconnect()
      controls.dispose()
      scene.traverse((o) => {
        o.geometry?.dispose()
        o.material?.dispose()
      })
      light.shadow.dispose()
      renderer.dispose()
      canvas.remove()
    },
  }
}
