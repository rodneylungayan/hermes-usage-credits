// hermes-usage-credits: native Hermes Desktop half. Plain ESM, no build step.
// Talks to dashboard/plugin_api.py through ctx.rest (/api/plugins/hermes-usage-credits).
// Adds: a "Credits" page + sidebar row, and a status-bar chip with the lowest % left.
import { ROUTES_AREA, SIDEBAR_NAV_AREA, STATUSBAR_AREAS, host } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'hermes-usage-credits'
const COLORS = { ok: '#3fb97a', mid: '#e0a93b', low: '#e5534b' }
const NAMES = {
  anthropic: 'Claude (Anthropic)',
  'openai-codex': 'ChatGPT (Codex)',
  openrouter: 'OpenRouter',
  nous: 'Nous Portal',
  'xai-oauth': 'xAI (Grok)',
  zai: 'Z.AI',
  unknown: 'Unknown provider'
}

const tone = pct => (pct < 10 ? 'low' : pct < 30 ? 'mid' : 'ok')
const label = id => NAMES[id] || id

function resetText(resetsAt) {
  if (typeof resetsAt !== 'number') return ''
  const s = Math.round(resetsAt - Date.now() / 1000)
  if (s <= 0) return 'resetting now'
  const m = Math.floor(s / 60)
  if (m < 60) return `resets in ${Math.max(1, m)}m`
  const h = Math.floor(m / 60)
  if (h < 48) return `resets in ${h}h ${m % 60}m`
  return `resets in ${Math.floor(h / 24)}d ${h % 24}h`
}

const tokens = n => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n))

// The email when Hermes knows it, else "Login 2". A single anonymous login stays unlabelled.
function accountText(c) {
  if (c.account) return c.account
  return c.loginCount > 1 && c.loginLabel ? c.loginLabel : ''
}

function lowestLeft(cards) {
  let best = null
  for (const c of cards || []) {
    if (c.status !== 'ok') continue
    for (const w of c.windows || []) if (!best || w.pctLeft < best.pctLeft) best = { provider: c.provider, pctLeft: w.pctLeft, label: w.label }
  }
  return best
}

const S = {
  muted: { color: 'var(--ui-text-tertiary)', fontSize: '0.75rem' },
  box: { border: '1px solid var(--ui-stroke-secondary)', borderRadius: 8, padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }
}

function useRest(ctx, path) {
  const [state, setState] = useState({ loading: true, data: null, error: null })
  const load = useCallback(
    extra => {
      setState(s => ({ loading: true, data: s.data, error: null }))
      ctx
        .rest(path + (extra || ''), { timeoutMs: 60000 })
        .then(data => setState({ loading: false, data, error: null }))
        .catch(e => setState({ loading: false, data: null, error: String((e && e.message) || e) }))
    },
    [ctx, path]
  )
  useEffect(() => load(), [load])
  return [state, load]
}

function Bar({ w }) {
  const t = tone(w.pctLeft)
  return jsxs('div', {
    children: [
      jsxs('div', {
        style: { display: 'flex', justifyContent: 'space-between', fontSize: '0.8125rem', marginBottom: 4 },
        children: [
          jsx('span', { style: { color: 'var(--ui-text-secondary)' }, children: w.label }),
          jsx('span', { style: { color: COLORS[t], fontWeight: 600 }, children: `${Math.round(w.pctLeft)}% left` })
        ]
      }),
      jsx('div', {
        style: { height: 8, borderRadius: 999, background: 'var(--ui-stroke-secondary)', overflow: 'hidden' },
        children: jsx('div', { style: { height: '100%', width: `${Math.max(2, w.pctLeft)}%`, background: COLORS[t], borderRadius: 999 } })
      }),
      w.resetsAt ? jsx('div', { style: { ...S.muted, marginTop: 3 }, children: resetText(w.resetsAt) }) : null
    ]
  })
}

// What Hermes itself used for one provider (its own session history). Recorded use, not an
// account limit, so the bar is a share of all Hermes use, never "% left".
function hermesSummary(h) {
  if (!h || !h['7d'] || !h['30d']) return null
  const w = h['7d']
  const m = h['30d']
  if (m.tokens === 0) return { empty: true, barPct: 0 }
  return {
    empty: false,
    barPct: w.tokens > 0 ? Math.max(2, w.sharePct) : 0,
    line7: `${w.sharePct}% of Hermes use · ${w.sessions} sessions · ${tokens(w.tokens)} tokens · $${w.costUsd.toFixed(2)}`,
    line30: `30 days: ${m.sessions} sessions · ${tokens(m.tokens)} tokens · $${m.costUsd.toFixed(2)}`
  }
}

function HermesUse({ c, ok }) {
  if (!ok) return jsx('div', { style: S.muted, children: 'Hermes session history could not be read.' })
  const s = hermesSummary(c.hermes)
  if (!s) return null
  return jsxs('div', {
    style: { borderTop: '1px dashed var(--ui-stroke-secondary)', paddingTop: 10, display: 'flex', flexDirection: 'column', gap: 3 },
    children: [
      jsxs('div', {
        style: { display: 'flex', justifyContent: 'space-between', fontSize: '0.8125rem' },
        children: [jsx('span', { style: { color: 'var(--ui-text-secondary)' }, children: `Used by Hermes · 7 days${c.hermesScope === 'provider' ? ' · all logins on this provider' : ''}` }), s.empty ? jsx('span', { style: S.muted, children: 'none recorded' }) : null]
      }),
      jsx('div', {
        style: { height: 8, borderRadius: 999, background: 'var(--ui-stroke-secondary)', overflow: 'hidden' },
        children: jsx('div', { style: { height: '100%', width: `${s.barPct}%`, background: 'var(--ui-accent)', borderRadius: 999 } })
      }),
      s.empty
        ? jsx('div', { style: S.muted, children: 'No Hermes sessions recorded for this provider in the last 30 days.' })
        : jsx('div', { style: S.muted, children: s.line7 }),
      s.empty ? null : jsx('div', { style: S.muted, children: s.line30 })
    ]
  })
}

function Card({ c, hermesOk }) {
  const bad = c.status === 'limited' || c.status === 'error'
  return jsxs('div', {
    style: S.box,
    children: [
      jsxs('div', {
        style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 },
        children: [
          jsxs('div', {
            style: { display: 'flex', flexDirection: 'column', minWidth: 0 },
            children: [
              jsx('span', { style: { fontWeight: 600 }, children: label(c.provider) }),
              accountText(c) ? jsx('span', { style: { ...S.muted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, children: accountText(c) }) : null
            ]
          }),
          c.plan ? jsx('span', { style: S.muted, children: c.plan }) : null
        ]
      }),
      c.status === 'ok'
        ? c.windows.map((w, i) => jsx(Bar, { w }, i))
        : jsx('div', {
            style: {
              fontSize: '0.8125rem',
              padding: '8px 10px',
              borderLeft: `3px solid ${bad ? COLORS.low : c.status === 'unverified' ? COLORS.mid : 'var(--ui-stroke-secondary)'}`,
              color: 'var(--ui-text-secondary)'
            },
            children: c.reason || 'No data.'
          }),
      c.status === 'ok' && c.notes && c.notes.length ? jsx('div', { style: S.muted, children: c.notes.join(' ') }) : null,
      jsx(HermesUse, { c, ok: hermesOk })
    ]
  })
}

function btn(on) {
  return {
    padding: '4px 12px',
    borderRadius: 6,
    cursor: 'pointer',
    border: `1px solid ${on ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)'}`,
    background: 'transparent',
    color: on ? 'var(--ui-text-secondary)' : 'var(--ui-text-tertiary)'
  }
}

function Limits({ ctx }) {
  const [st, load] = useRest(ctx, '/credits')
  const d = st.data
  return jsxs('div', {
    style: { display: 'flex', flexDirection: 'column', gap: 12 },
    children: [
      jsxs('div', {
        style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 },
        children: [
          jsx('span', { style: S.muted, children: 'Numbers come from the logins Hermes holds, not from other tools on this PC.' }),
          jsx('button', { type: 'button', style: btn(false), disabled: st.loading, onClick: () => load('?refresh=true'), children: st.loading ? 'Loading...' : 'Refresh' })
        ]
      }),
      st.error ? jsx('div', { style: { color: COLORS.low }, children: `Could not load: ${st.error}` }) : null,
      d && d.source === 'demo' ? jsx('div', { style: S.muted, children: 'Sample data. Not a real account.' }) : null,
      !d && st.loading ? jsx('div', { style: S.muted, children: 'Asking each provider. This takes about 10 to 15 seconds the first time.' }) : null,
      d && d.authOk === false ? jsx('div', { style: { color: COLORS.low }, children: 'Could not read the Hermes login list. Run `hermes auth list` to check.' }) : null,
      jsx('div', {
        style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12 },
        children: ((d && d.cards) || []).map(c => jsx(Card, { c, hermesOk: !d || d.hermesUsageOk !== false }, c.cardId || c.provider))
      })
    ]
  })
}

function Usage({ ctx }) {
  const [range, setRange] = useState('7d')
  const [st] = useRest(ctx, `/usage?range=${range}`)
  const d = st.data
  const max = d ? Math.max(1, ...d.daily.map(x => x.tokens)) : 1
  const stat = (n, l) => jsxs('div', { style: { ...S.box, minWidth: 110, padding: '10px 16px' }, children: [jsx('div', { style: { fontSize: '1.4rem', fontWeight: 600 }, children: n }), jsx('div', { style: S.muted, children: l })] })
  return jsxs('div', {
    style: { display: 'flex', flexDirection: 'column', gap: 12 },
    children: [
      jsxs('div', {
        style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 },
        children: [
          jsx('div', { style: { display: 'flex', gap: 4 }, children: ['24h', '7d', '30d'].map(r => jsx('button', { key: r, type: 'button', style: btn(r === range), onClick: () => setRange(r), children: r })) }),
          jsx('span', { style: S.muted, children: "From Hermes' own session history. Cost is Hermes' estimate." })
        ]
      }),
      st.error ? jsx('div', { style: { color: COLORS.low }, children: `Could not load: ${st.error}` }) : null,
      d
        ? jsxs('div', {
            style: { display: 'flex', flexDirection: 'column', gap: 12 },
            children: [
              jsxs('div', { style: { display: 'flex', gap: 12, flexWrap: 'wrap' }, children: [stat(d.totals.sessions, 'sessions'), stat(tokens(d.totals.tokens), 'tokens'), stat(`$${d.totals.costUsd.toFixed(2)}`, 'est. cost')] }),
              d.totals.sessions === 0 ? jsx('div', { style: S.muted, children: 'No sessions in this range.' }) : null,
              d.daily.length
                ? jsx('div', {
                    style: { ...S.box, flexDirection: 'row', alignItems: 'flex-end', gap: 4, height: 140 },
                    children: d.daily.map(x =>
                      jsx('div', { key: x.day, title: `${x.day}: ${tokens(x.tokens)} tokens`, style: { flex: 1, maxWidth: 48, height: `${Math.max(3, (x.tokens / max) * 100)}%`, background: 'var(--ui-accent)', borderRadius: '3px 3px 0 0' } })
                    )
                  })
                : null,
              ...d.providers.map(p => jsxs('div', { key: p.provider, style: { display: 'flex', justifyContent: 'space-between', fontSize: '0.8125rem', borderBottom: '1px solid var(--ui-stroke-secondary)', padding: '6px 4px' }, children: [jsx('span', { children: label(p.provider) }), jsx('span', { style: S.muted, children: `${p.sessions} sessions · ${tokens(p.tokens)} tokens · $${p.costUsd.toFixed(2)}` })] }))
            ]
          })
        : st.loading ? jsx('div', { style: S.muted, children: 'Loading...' }) : null
    ]
  })
}

function makePage(ctx) {
  return function Page() {
    const [tab, setTab] = useState('limits')
    return jsxs('div', {
      style: { padding: 16, display: 'flex', flexDirection: 'column', gap: 14, overflow: 'auto', height: '100%' },
      children: [
        jsx('div', { style: { display: 'flex', gap: 6 }, children: [['limits', 'Limits'], ['usage', 'Usage']].map(([k, t]) => jsx('button', { key: k, type: 'button', style: btn(tab === k), onClick: () => setTab(k), children: t })) }),
        tab === 'limits' ? jsx(Limits, { ctx }) : jsx(Usage, { ctx })
      ]
    })
  }
}

function makeChip(ctx) {
  return function Chip() {
    const [low, setLow] = useState(null)
    useEffect(() => {
      let alive = true
      const poll = () => ctx.rest('/credits', { timeoutMs: 60000 }).then(d => alive && setLow(lowestLeft(d.cards))).catch(() => {})
      poll()
      const stop = ctx.setInterval(poll, 5 * 60 * 1000)
      return () => { alive = false; stop() }
    }, [])
    if (!low) return null
    return jsx('button', {
      type: 'button',
      title: `${label(low.provider)}: ${low.label}`,
      onClick: () => host.navigate('/credits'),
      style: { padding: '0 6px', fontSize: '0.6875rem', color: COLORS[tone(low.pctLeft)], background: 'transparent', border: 0, cursor: 'pointer' },
      children: `${Math.round(low.pctLeft)}% left`
    })
  }
}

export default {
  id: ID,
  name: 'Usage Credits',
  register(ctx) {
    const Page = makePage(ctx)
    const Chip = makeChip(ctx)
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: '/credits' }, render: () => jsx(Page, {}) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: '/credits', label: 'Credits', codicon: 'pulse' } },
      { id: 'chip', area: STATUSBAR_AREAS.right, order: 140, render: () => jsx(Chip, {}) }
    ])
  }
}
