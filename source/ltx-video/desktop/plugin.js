import { Button, Textarea, TRANSCRIPT_DIRECTIVE_AREA, host, useValue } from '@hermes/plugin-sdk'
import { useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const id = 'ltx-video'
const fields = [
  ['resolution', '해상도'], ['duration', '길이(초)'], ['aspectRatio', '화면 비율'],
  ['fps', '프레임(fps)'], ['audio', '오디오']
]
const unavailable = '이 채팅에서 폼을 열 수 없습니다. 채팅에 옵션을 직접 입력해 주세요.'
const fullWidth = { width: '100%', minWidth: 0 }
const notice = text => jsx('p', { role: 'alert', children: text })

function FormCard({ ctx, formId, sessionId }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)
  const [handedOff, setHandedOff] = useState(false)
  const unlockTimer = useRef(null)
  const stored = useValue(host.state.focusedStoredSessionId)
  const runtime = useValue(host.state.focusedSessionId)
  const gateway = useValue(host.state.gateway)
  const busy = useValue(host.state.busy)
  const owner = useValue(host.state.focusedSessionOwner)
  const profile = useValue(host.state.profile)
  const connection = useValue(host.state.connectionId)
  const focused = stored === sessionId || runtime === sessionId
  const onRoute = !owner || (owner.profile === profile && (!owner.connectionId || owner.connectionId === (connection || 'local')))
  const canLoad = focused && onRoute && gateway === 'open'
  useEffect(() => {
    // ctx.rest follows the active gateway, not the source of a background chat tile.
    if (!canLoad || data) return
    let active = true
    setError('')
    ctx.rest(`/forms/${formId}`, { timeoutMs: 10000 }).then(form => {
      if (active) setData(form)
    }).catch(() => {
      if (active) setError('옵션을 불러오지 못했습니다. 채팅에서 새 LTX 폼을 요청해 주세요.')
    })
    return () => { active = false }
  }, [ctx, formId, canLoad, data])
  useEffect(() => () => clearTimeout(unlockTimer.current), [])
  if (!data) {
    const waiting = !focused ? '이 채팅을 선택하면 LTX 옵션을 불러옵니다.' :
      !onRoute ? '이 채팅이 속한 게이트웨이에서 폼을 열어 주세요.' :
      gateway !== 'open' ? '게이트웨이에 연결되면 LTX 옵션을 불러옵니다.' : 'LTX 영상 옵션을 불러오는 중…'
    return error && canLoad ? notice(error) : jsx('p', { role: 'status', children: waiting })
  }

  const { values, options } = data
  const canSend = canLoad && !busy
  function submit(event) {
    event.preventDefault()
    if (!canSend || unlockTimer.current !== null) return
    const get = key => event.currentTarget.elements.namedItem(key).value
    const prompt = get('prompt')
    if (!prompt.trim()) {
      setError('프롬프트를 입력해 주세요.')
      return
    }
    const out = { prompt, resolution: get('resolution'), duration: Number(get('duration')),
      aspectRatio: get('aspectRatio'), fps: Number(get('fps')), audio: get('audio') === 'true' }
    if (!host.composer.submit(sessionId, 'ltx-video generate ' + JSON.stringify(out))) {
      setError('현재 채팅에 요청을 보내지 못했습니다. 채팅을 연 상태에서 다시 눌러 주세요.')
      return
    }
    setError('')
    setHandedOff(true)
    setChecking(true)
    // The SDK only acknowledges the composer, not delivery to the gateway.
    unlockTimer.current = setTimeout(() => {
      unlockTimer.current = null
      setChecking(false)
    }, 1500)
  }
  return jsxs('form', { onSubmit: submit, style: { display: 'grid', gap: 8, maxWidth: 640 }, children: [
    jsx('strong', { children: '🎬 LTX 영상 옵션' }),
    jsxs('label', { children: ['프롬프트', jsx(Textarea, { name: 'prompt', defaultValue: values.prompt, rows: 4, style: fullWidth })] }),
    ...fields.map(([key, label]) => jsxs('label', {
      style: { display: 'grid', gridTemplateColumns: '110px 1fr', alignItems: 'center' }, children: [label,
        jsx('select', { name: key, defaultValue: String(values[key]), style: { ...fullWidth,
          backgroundColor: 'var(--ui-bg-editor)', color: 'var(--ui-text-primary)' },
          children: options[key].map(value => jsx('option', { value: String(value),
            children: key === 'audio' ? (value ? '켬' : '끔') : String(value) }, String(value))) })]
    }, key)),
    error ? notice(error) : null,
    handedOff && !error ? jsx('p', { role: 'status',
      children: '채팅에 생성 요청이 표시되는지 확인하세요. 표시되지 않을 때만 다시 보내세요.' }) : null,
    jsx(Button, { type: 'submit', disabled: !canSend || checking, style: { justifySelf: 'start' },
      children: handedOff ? '다시 보내기' : 'Proceed' })
  ] })
}

export default {
  id,
  name: 'LTX Video',
  register(ctx) {
    ctx.register({ id: 'options-form', area: TRANSCRIPT_DIRECTIVE_AREA, data: {
      name: 'ltx-video-form',
      render({ attrs, sessionId, streaming }) {
        if (streaming) return null
        if (!sessionId || !host.composer?.submit || !/^[0-9a-f]{32}$/.test(attrs.id)) return notice(unavailable)
        return jsx(FormCard, { ctx, formId: attrs.id, sessionId }, `${sessionId}:${attrs.id}`)
      }
    } })
  }
}
