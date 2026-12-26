import { useEffect, useRef, useState } from 'react'
import { Btn } from './kit'
import { orbit, viewAt } from './camera'

const webm =
  typeof MediaRecorder !== 'undefined' &&
  MediaRecorder.isTypeSupported('video/webm') &&
  typeof HTMLCanvasElement.prototype.captureStream === 'function'

export function CameraPanel({ api, host, path, request, rev, model, editable, change }) {
  const [library, show] = useState(),
    [error, fail] = useState(''),
    [busy, work] = useState(false)
  const [views, set] = useState([]),
    [name, title] = useState(''),
    [seconds, duration] = useState(2)
  const [cursor, move] = useState(0),
    [playing, play] = useState(false)
  const frame = useRef(0),
    recording = useRef()
  const [video, clip] = useState(''),
    [capturing, capture] = useState(false)
  useEffect(
    () => () => {
      if (video) URL.revokeObjectURL(video)
    },
    [video],
  )
  function cancelRecording() {
    const rec = recording.current
    if (!rec) return
    recording.current = null
    if (rec.state !== 'inactive') rec.stop()
    rec.stream.getTracks().forEach((track) => track.stop())
  }
  const [selected, choose] = useState('')
  const end = views.length - 1
  const valid = Number(seconds) >= 0.5 && Number(seconds) <= 30
  function stop() {
    cancelRecording()
    capture(false)
    cancelAnimationFrame(frame.current)
    play(false)
  }
  useEffect(() => {
    const canvas = host.current.querySelector('canvas')
    canvas.addEventListener('pointerdown', stop)
    canvas.addEventListener('wheel', stop)
    canvas.addEventListener('resetview', stop)
    const pause = () => {
      if (document.hidden) stop()
    }
    document.addEventListener('visibilitychange', pause)
    return () => {
      cancelAnimationFrame(frame.current)
      canvas.removeEventListener('pointerdown', stop)
      canvas.removeEventListener('wheel', stop)
      canvas.removeEventListener('resetview', stop)
      document.removeEventListener('visibilitychange', pause)
      cancelRecording()
    }
  }, [])
  useEffect(() => {
    stop()
  }, [change])
  async function load(save) {
    work(true)
    fail('')
    try {
      const result = await request(
        path + '/' + rev + '/cameras',
        save ? { model, name: name.trim(), views, seconds: Number(seconds) } : undefined,
      )
      if (result.model !== model) throw Error('Reopen the correct model revision')
      show(result.paths)
      if (save) {
        choose(name.trim())
        title('')
      }
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  function edit(next, step) {
    stop()
    choose('')
    set(next)
    move(step)
  }
  function seek(step) {
    stop()
    move(step)
    api.current.show(viewAt(views, step))
  }
  function record() {
    let stream
    try {
      fail('')
      clip('')
      const canvas = host.current.querySelector('canvas')
      api.current.show(views[0])
      stream = canvas.captureStream(30)
      const rec = new MediaRecorder(stream, { mimeType: 'video/webm', videoBitsPerSecond: 5000000 })
      const chunks = []
      recording.current = rec
      rec.ondataavailable = (e) => {
        if (e.data.size) chunks.push(e.data)
      }
      rec.onerror = () => {
        if (recording.current === rec) {
          stop()
          fail('Camera recording failed')
        }
      }
      rec.onstop = () => {
        stream.getTracks().forEach((track) => track.stop())
        if (recording.current !== rec) return
        recording.current = null
        capture(false)
        if (chunks.length) clip(URL.createObjectURL(new Blob(chunks, { type: rec.mimeType })))
        else fail('No frames recorded. Keep the workspace visible.')
      }
      rec.start()
      capture(true)
      start(true)
    } catch (e) {
      stop()
      stream?.getTracks().forEach((track) => track.stop())
      fail(e.message)
    }
  }
  function start(fromFirst = false) {
    if (playing) {
      stop()
      return
    }
    play(true)
    host.current.scrollIntoView({ block: 'start' })
    const initial = fromFirst || cursor >= end ? 0 : cursor
    const began = performance.now()
    function tick(now) {
      const step = Math.min(end, initial + Math.max(0, now - began) / 1000 / Number(seconds))
      api.current.show(viewAt(views, step))
      move(step)
      if (step < end) frame.current = requestAnimationFrame(tick)
      else {
        play(false)
        const rec = recording.current
        if (rec?.state === 'recording') rec.stop()
      }
    }
    frame.current = requestAnimationFrame(tick)
  }
  function image() {
    const link = document.createElement('a')
    link.download = 'Vouch-R' + rev + '-view.png'
    link.href = api.current.png()
    link.click()
  }
  return (
    <details
      onToggle={(e) => {
        if (!e.currentTarget.open) stop()
        else if (!library && !busy) load(false)
      }}
    >
      <summary>Camera views and flythroughs</summary>
      <div className="row wrap">
        <Btn
          disabled={playing || busy || views.length >= 32}
          onClick={() => edit([...views, api.current.snapshot()], views.length)}
        >
          Add current view
        </Btn>
        <Btn
          disabled={playing || busy || views.length > 27}
          onClick={() => edit([...views, ...orbit(api.current.snapshot())], views.length)}
        >
          Add full orbit
        </Btn>
        <Btn disabled={playing} onClick={image}>
          Save view PNG
        </Btn>
      </div>
      <p>
        Orbit, pan or zoom between views. A path saves the camera only. Current filters and selections
        stay in effect. Check the route for obstructions.
      </p>
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
      {!!library?.length && (
        <label>
          Saved camera paths
          <select
            className="fam-input"
            value={selected}
            disabled={busy || playing}
            onChange={(e) => {
              const saved = library.find((p) => p.name === e.target.value)
              if (!saved) return
              set(saved.views)
              duration(saved.seconds)
              choose(saved.name)
              title('')
              move(0)
              api.current.show(saved.views[0])
            }}
          >
            <option value="" disabled>
              Choose saved path
            </option>
            {library.map((p) => (
              <option key={p.name} value={p.name}>
                {p.name} · {p.views.length} views
              </option>
            ))}
          </select>
        </label>
      )}
      {views.length > 0 && (
        <>
          <div className="row wrap">
            {views.map((view, i) => (
              <Btn key={i} disabled={busy} aria-pressed={cursor === i} onClick={() => seek(i)}>
                View {i + 1}
              </Btn>
            ))}
          </div>
          {end > 0 && (
            <>
              <div className="row wrap">
                <Btn disabled={busy || !valid} onClick={() => start()}>
                  {capturing ? 'Cancel recording' : playing ? 'Pause camera' : 'Play camera path'}
                </Btn>
                {webm && (
                  <Btn
                    disabled={playing || capturing || busy || !valid || seconds * end > 120}
                    onClick={record}
                  >
                    Record flythrough
                  </Btn>
                )}
                {video && (
                  <a download={'Vouch-R' + rev + '-flythrough.webm'} href={video}>
                    Download last WebM
                  </a>
                )}
                <small>
                  {(cursor * Number(seconds)).toFixed(1)} / {(end * Number(seconds)).toFixed(1)} s
                </small>
              </div>
              {webm && (
                <small>
                  Recording uses this canvas only, up to 120 seconds. Keep this tab visible. Moving the
                  camera cancels recording.
                </small>
              )}
              <input
                aria-label="Camera position"
                type="range"
                min="0"
                max={end}
                step="0.001"
                value={cursor}
                onChange={(e) => seek(Number(e.target.value))}
              />
              <label>
                Seconds per move
                <input
                  className="fam-input"
                  type="number"
                  min=".5"
                  max="30"
                  step=".5"
                  disabled={playing || busy}
                  value={seconds}
                  onChange={(e) => {
                    duration(e.target.value)
                    choose('')
                  }}
                />
              </label>
            </>
          )}
          <div className="row wrap">
            <Btn
              disabled={playing || busy || !Number.isInteger(cursor)}
              onClick={() =>
                edit(
                  views.map((v, i) => (i === cursor ? api.current.snapshot() : v)),
                  cursor,
                )
              }
            >
              Replace view
            </Btn>
            <Btn
              disabled={playing || busy || !Number.isInteger(cursor)}
              onClick={() => {
                const next = views.filter((_, i) => i !== cursor)
                const pos = Math.max(0, Math.min(cursor, next.length - 1))
                edit(next, pos)
                if (next.length) api.current.show(next[pos])
              }}
            >
              Remove view
            </Btn>
            <Btn
              disabled={playing || busy}
              onClick={() => {
                edit([], 0)
                title('')
              }}
            >
              Clear working path
            </Btn>
          </div>
          {editable && (
            <>
              <label>
                Path name
                <input
                  className="fam-input"
                  maxLength="80"
                  disabled={busy}
                  value={name}
                  onChange={(e) => title(e.target.value)}
                />
              </label>
              <Btn
                className="primary"
                disabled={!name.trim() || playing || busy || !valid}
                onClick={() => load(true)}
              >
                Save camera path
              </Btn>
            </>
          )}
        </>
      )}
    </details>
  )
}
