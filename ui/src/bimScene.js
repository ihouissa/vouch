import { watchTheme } from './appearance'
import * as T from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

// Only consume the server's own self-contained GLB derivatives.
export async function bimScene(host, path, compare, pick, signal) {
  const scene = new T.Scene()
  const objects = []
  async function load(file, earlier) {
    let bytes
    if (path.mesh) {
      bytes = Uint8Array.from(atob(path.mesh), (c) => c.charCodeAt(0)).buffer
    } else {
      const response = await fetch(path + file, { signal })
      if (!response.ok) throw new Error('The review mesh is unavailable.')
      bytes = await response.arrayBuffer()
    }
    const model = await new GLTFLoader().parseAsync(bytes, '')
    model.scene.traverse((o) => {
      if (o.isMesh) {
        o.earlier = earlier
        objects.push(o)
      }
    })
    scene.add(model.scene)
  }
  await load('model.glb', false)
  if (compare) await load('previous.glb', true)
  const release = () =>
    objects.forEach((o) => {
      o.geometry.dispose()
      o.material.dispose()
    })
  if (signal.aborted) {
    release()
    return
  }
  const css = getComputedStyle(host)
  const colour = (key) => css.getPropertyValue('--scene-' + key).trim()
  const renderer = new T.WebGLRenderer({ antialias: true, alpha: true })
  const canvas = renderer.domElement
  host.append(canvas)
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  for (const mesh of objects) {
    mesh.material.dispose()
    mesh.material = new T.MeshStandardMaterial({ roughness: 0.85, side: T.DoubleSide })
  }
  const light = new T.DirectionalLight(0xffffff, 2)
  light.position.set(-2, 4, 2)
  scene.add(light, new T.HemisphereLight(0xffffff, 0xc5d0df, 1.8))
  const camera = new T.PerspectiveCamera(36, 1, 0.001, 10000)
  const controls = new OrbitControls(camera, canvas)
  const pin = new T.Group()
  const ring = new T.RingGeometry(0.52, 1, 32)
  const edge = new T.RingGeometry(0.4, 1.14, 32)
  for (const [shape, color, order] of [
    [edge, 0xffffff, 10],
    [ring, colour('selected'), 11],
  ]) {
    const outline = new T.Mesh(
      shape,
      new T.MeshBasicMaterial({ color, transparent: true, depthTest: false, depthWrite: false }),
    )
    outline.renderOrder = order
    pin.add(outline)
  }
  pin.visible = false
  scene.add(pin)
  const render = () => {
    if (pin.visible) {
      pin.quaternion.copy(camera.quaternion)
      const depth = pin.position
        .clone()
        .sub(camera.position)
        .dot(camera.getWorldDirection(new T.Vector3()))
      pin.scale.setScalar(
        (Math.max(0, depth) * 2 * Math.tan((camera.getEffectiveFOV() * Math.PI) / 360) * 10) /
          Math.max(host.clientHeight, 1),
      )
    }
    renderer.render(scene, camera)
  }
  const extent = new T.Box3()
  scene.updateMatrixWorld(true)
  for (const mesh of objects) extent.expandByObject(mesh)
  const direction = new T.Vector3(1, 0.85, 1.35).normalize()
  function frame(box) {
    const radius = Math.max(0.001, box.getSize(new T.Vector3()).length() / 2)
    const distance = radius * 3.5
    camera.near = distance / 10000
    camera.far = distance * 100
    camera.updateProjectionMatrix()
    box.getCenter(controls.target)
    camera.position.copy(controls.target).addScaledVector(direction, distance)
    controls.update()
    render()
  }
  const resize = () => {
    const w = host.clientWidth,
      h = host.clientHeight
    if (!w || !h) return
    renderer.setSize(w, h)
    camera.aspect = w / h
    // Keep the shorter side in frame as chat opens or a phone rotates.
    // Camera targets and stored eye positions remain unchanged.
    camera.zoom = Math.min(1, camera.aspect)
    camera.updateProjectionMatrix()
    render()
  }
  resize()
  frame(extent)
  const stopTheme = watchTheme(() => {
    for (const mesh of objects) if (mesh.palette) mesh.material.color.set(colour(mesh.palette))
    pin.children[1].material.color.set(colour('selected'))
    render()
  })
  const observer = new ResizeObserver(resize)
  observer.observe(host)
  controls.addEventListener('change', render)
  let start
  canvas.onpointerdown = (e) => {
    start = [e.clientX, e.clientY]
  }
  canvas.onpointerup = (e) => {
    if (!start || Math.hypot(e.clientX - start[0], e.clientY - start[1]) > 4) return
    const box = canvas.getBoundingClientRect()
    const ray = new T.Raycaster()
    ray.setFromCamera(
      {
        x: (2 * (e.clientX - box.left)) / box.width - 1,
        y: 1 - (2 * (e.clientY - box.top)) / box.height,
      },
      camera,
    )
    const hit = ray.intersectObjects(
      objects.filter((m) => m.visible),
      false,
    )[0]
    if (hit)
      pick(hit.object.userData.elementId, {
        face: hit.faceIndex,
        weights: hit.barycoord.toArray(),
        point: [hit.point.x, -hit.point.z, hit.point.y],
        camera: snapshot(),
      })
  }
  let focused = ''
  const fullSize = extent.getSize(new T.Vector3()).length()
  const centre = extent.getCenter(new T.Vector3())
  const snapshot = () => ({ eye: camera.position.toArray(), target: controls.target.toArray() })
  return {
    snapshot,
    mark(point) {
      pin.visible = !!point
      if (point) pin.position.set(point[0], point[2], -point[1])
      render()
    },
    show(view) {
      camera.position.fromArray(view.eye)
      controls.target.fromArray(view.target)
      const distance = camera.position.distanceTo(controls.target)
      camera.near = Math.max(0.00001, distance / 10000)
      camera.far = Math.max(distance * 100, camera.position.distanceTo(centre) + fullSize)
      camera.updateProjectionMatrix()
      if (!controls.update()) render()
    },
    png() {
      const original = renderer.getPixelRatio()
      const size = renderer.getSize(new T.Vector2())
      try {
        renderer.setPixelRatio(
          Math.min(2560, renderer.capabilities.maxTextureSize) / Math.max(size.x, size.y),
        )
        render()
        return canvas.toDataURL('image/png')
      } finally {
        renderer.setPixelRatio(original)
        render()
      }
    },
    reset() {
      canvas.dispatchEvent(new Event('resetview'))
      frame(extent)
    },
    update(ids, isolate, before, hidden, scope) {
      const ignored = new Set(hidden)
      const group = scope && new Set(scope)
      const box = new T.Box3()
      for (const mesh of objects) {
        const id = mesh.userData.elementId
        const index = ids.indexOf(id)
        const dim = ids.length > 0 && index < 0
        mesh.visible =
          mesh.earlier === before && !ignored.has(id) && (group ? group.has(id) : !(isolate && dim))
        const mat = mesh.material
        const type = mesh.userData.type
        const surface = { space: 'added', slab: 'slab', door: 'plate', window: 'column' }[type]
        mesh.palette =
          index === 0
            ? 'selected'
            : index === 1
              ? 'added'
              : id.startsWith('incoming::')
                ? 'column'
                : surface || 'wall'
        mat.color.set(colour(mesh.palette))
        const room = type === 'space' && index < 0
        mat.transparent = dim || room
        mat.opacity = dim ? 0.12 : room ? 0.24 : 1
        mat.depthWrite = !mat.transparent
        if ((group || index >= 0) && mesh.visible) box.expandByObject(mesh)
      }
      const next = (scope || isolate) && !box.isEmpty() ? JSON.stringify(scope || ids) : ''
      if (next !== focused) frame(next ? box : extent)
      else render()
      focused = next
    },
    dispose() {
      for (const child of pin.children) {
        child.geometry.dispose()
        child.material.dispose()
      }
      stopTheme()
      observer.disconnect()
      controls.dispose()
      release()
      renderer.dispose()
      canvas.remove()
    },
  }
}
