import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { SourceTextModule, SyntheticModule, createContext } from 'node:vm'

const id = 'a'.repeat(32)
const prompt = 'The puppy smiles. ' + '장면 🎬 "motion"\n'.repeat(200)
const supplied = { prompt, resolution: '540p', duration: 2, aspectRatio: '9:16', fps: 24, audio: false }
const options = { resolution: ['540p', '720p'], duration: [2, 3], aspectRatio: ['9:16'], fps: [24, 25], audio: [true, false] }

async function mount({ owner = 'form-owner', focused = owner, streaming = false, attrs = { id }, values = supplied,
  failLoad = false, gateway = 'open', ownerProfile = 'default', profile = 'default' } = {}) {
  const submissions = [], reads = [], state = [], timers = new Map()
  let cursor = 0, directive, accept = false
  const effects = []
  const jsx = (type, props) => ({ type, props })
  const atom = get => ({ get })
  const host = { composer: { submit: (owner, text) => { submissions.push({ owner, text }); return accept } },
    state: { focusedStoredSessionId: atom(() => focused), focusedSessionId: atom(() => null),
      gateway: atom(() => gateway), busy: atom(() => false), profile: atom(() => profile),
      focusedSessionOwner: atom(() => ({ profile: ownerProfile, connectionId: 'local' })), connectionId: atom(() => null) } }
  const react = {
    useEffect(fn, deps) {
      const at = cursor++
      if (!state[at] || !deps.every((dep, index) => Object.is(state[at].deps[index], dep))) {
        const previous = state[at]
        const current = { deps }
        state[at] = current
        effects.push(() => { previous?.cleanup?.(); current.cleanup = fn() })
      }
    },
    useState: initial => { const at = cursor++; if (!(at in state)) state[at] = initial; return [state[at], value => { state[at] = value }] },
    useRef: initial => { const at = cursor++; return state[at] ??= { current: initial } }
  }
  const context = createContext({ setTimeout: fn => { const key = {}; timers.set(key, fn); return key },
    clearTimeout: key => timers.delete(key) })
  const imports = {
    '@hermes/plugin-sdk': { host, useValue: store => store.get(), Button: 'button', Textarea: 'textarea', TRANSCRIPT_DIRECTIVE_AREA: 'transcript.directives' },
    'react': react,
    'react/jsx-runtime': { jsx, jsxs: jsx }
  }
  const module = new SourceTextModule(readFileSync(new URL('../desktop/plugin.js', import.meta.url), 'utf8'), { context })
  await module.link(name => {
    const props = imports[name]
    return new SyntheticModule(Object.keys(props), function () {
      for (const [key, value] of Object.entries(props)) this.setExport(key, value)
    }, { context })
  })
  await module.evaluate()
  module.namespace.default.register({ register: ({ data }) => { directive = data }, rest: async path => {
    reads.push(path)
    if (failLoad) throw Error('offline')
    return { values, options }
  } })
  assert.equal(directive.name, 'ltx-video-form')
  const render = () => {
    cursor = 0
    let view = directive.render({ attrs, streaming, sessionId: owner })
    while (typeof view?.type === 'function') view = view.type(view.props)
    return view
  }
  const settle = async () => { render(); effects.splice(0).forEach(effect => effect()); await new Promise(resolve => setImmediate(resolve)) }
  await settle()
  return { render, submissions, reads, allow: () => { accept = true },
    focus: async (next, nextProfile = profile) => { focused = next; profile = nextProfile; await settle() },
    connect: next => { gateway = next },
    expire: () => { for (const [key, fn] of timers) { timers.delete(key); fn() } } }
}

function find(view, test) {
  if (!view || typeof view !== 'object') return
  if (Array.isArray(view)) return view.map(node => find(node, test)).find(Boolean)
  return test(view) ? view : find(view.props?.children, test)
}
const submit = (ui, text) => find(ui.render(), node => node.type === 'form').props.onSubmit({
  preventDefault() {}, currentTarget: { elements: { namedItem: key => ({ value: String({ ...supplied, prompt: text, fps: 25 }[key]) }) } }
})

test('native form sends a long edited prompt intact to its owning conversation and retries after refusal', async () => {
  const ui = await mount()
  assert.deepEqual(ui.reads, [`/forms/${id}`])
  assert.equal(find(ui.render(), node => node.type === 'textarea').props.defaultValue, prompt)
  const edited = prompt + 'Final user edit.'
  submit(ui, edited)
  assert.ok(find(ui.render(), node => node.props.role === 'alert'))
  assert.equal(find(ui.render(), node => node.type === 'button').props.disabled, false)
  ui.allow()
  submit(ui, edited)
  assert.equal(find(ui.render(), node => node.type === 'button').props.disabled, true)
  assert.ok(ui.submissions[1].text.length > 2048)
  assert.equal(ui.submissions[1].owner, 'form-owner')
  assert.deepEqual(JSON.parse(ui.submissions[1].text.slice('ltx-video generate '.length)), { ...supplied, prompt: edited, fps: 25 })
  submit(ui, edited)
  assert.equal(ui.submissions.length, 2)
})

test('loads the form when its owning chat gains focus, not from a different profile', async () => {
  const ui = await mount({ focused: 'other-profile-chat', profile: 'other' })
  assert.deepEqual(ui.reads, [])
  await ui.focus('form-owner')
  assert.deepEqual(ui.reads, [])
  await ui.focus('form-owner', 'default')
  assert.deepEqual(ui.reads, [`/forms/${id}`])
  assert.ok(find(ui.render(), node => node.type === 'form'))
})

test('does not submit while disconnected or permanently lock on a composer-only acknowledgement', async () => {
  const ui = await mount()
  ui.allow() // The SDK may return true even though it drops the turn during a backend switch.
  ui.connect('connecting')
  assert.equal(find(ui.render(), node => node.type === 'button').props.disabled, true)
  submit(ui, prompt)
  assert.equal(ui.submissions.length, 0)
  ui.connect('open')
  submit(ui, prompt)
  assert.equal(ui.submissions.length, 1)
  assert.notEqual(find(ui.render(), node => node.type === 'button').props.children, '요청 제출됨')
  ui.expire()
  assert.equal(find(ui.render(), node => node.type === 'button').props.disabled, false)
  assert.equal(ui.submissions.length, 1) // never automatically retries
})

test('does not send empty edits, look up an invalid ID, or fetch a streaming card', async () => {
  const ui = await mount()
  submit(ui, '   ')
  assert.equal(ui.submissions.length, 0)
  assert.deepEqual((await mount({ attrs: { id: '../last.json' } })).reads, [])
  assert.deepEqual((await mount({ streaming: true })).reads, [])
  assert.deepEqual((await mount({ owner: null })).reads, [])
  assert.ok(find((await mount({ failLoad: true })).render(), node => node.props.role === 'alert'))
})
