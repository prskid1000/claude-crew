// kit-config.mjs: the kit's settings layers for node scripts, as lib.ps1 Resolve-KitConfig and kitbag.py config_layers (SETUP.md "Org layer"):
// Usage: import { kitConfig, kitPin, kitParam } from '<kit>/skills/crafty/kit-config.mjs'
// kitConfig(kit) = org (<kit>/org/kit.org.json, person-keyed settings dropped) < personal (kit.personal.local.json) < machine (kit.local.json);
// an org "_locks" {key: reason} key keeps the org value. kitPin(kit, key): a number pin through the same layers, else undefined.
// A kit worktree reads the main clone's local files and org layer. Inputs: those files; KIT_ORG_DIR. Exit codes: none (a module).
import { readFileSync, existsSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'

const PERSONAL = ['tracker.owner', 'memory', 'guard.writeRoots', 'setup.ownerOnly', 'deploy.ssh.key']   // never from the shared org layer
const readJson = (f) => { try { return JSON.parse(readFileSync(f, 'utf8')) } catch { return {} } }
const isObj = (x) => x && typeof x === 'object' && !Array.isArray(x)
const at = (o, k) => k.split('.').reduce((x, y) => x?.[y], o)
// a worktree (.git is a file): the main clone
export const mainKit = (kit) => { try { const gd = resolve(kit, readFileSync(join(kit, '.git'), 'utf8').slice(8).trim()); return resolve(gd, readFileSync(join(gd, 'commondir'), 'utf8').trim(), '..') } catch { return kit } }
const files = (kit) => { const own = join(kit, 'skills', 'crafty', 'kit.local.json'), base = existsSync(own) ? kit : mainKit(kit)
  return { org: join(process.env.KIT_ORG_DIR || join(existsSync(join(kit, 'org')) ? kit : base, 'org'), 'kit.org.json'), personal: join(base, 'skills', 'crafty', 'kit.personal.local.json'), machine: join(base, 'skills', 'crafty', 'kit.local.json') } }
// objects per key, lists of named objects per name, else the later layer
export const mergeCfg = (b, o) => {
  if (b == null) return o; if (o == null) return b
  if (isObj(b) && isObj(o)) { const r = { ...b }; for (const k of Object.keys(o)) r[k] = mergeCfg(r[k], o[k]); return r }
  const named = (l) => Array.isArray(l) && l.length && l.every((x) => isObj(x) && x.name)
  if (named(b) && named(o)) { const m = new Map(); for (const x of [...b, ...o]) m.set(x.name, mergeCfg(m.get(x.name), x)); return [...m.values()] }
  return o
}
export const orgConfig = (kit) => { const org = readJson(files(kit).org)
  for (const k of PERSONAL) { const p = k.split('.'), parent = p.length > 1 ? at(org, p.slice(0, -1).join('.')) : org; if (isObj(parent)) delete parent[p.at(-1)]; if (isObj(org._locks)) delete org._locks[k] }
  return org }
export const kitConfig = (kit) => {
  const f = files(kit), org = orgConfig(kit), eff = mergeCfg(mergeCfg(org, readJson(f.personal)), readJson(f.machine))
  for (const k of Object.keys(org._locks || {})) { const p = k.split('.'), n = p.slice(0, -1).reduce((o, x) => (isObj(o[x]) ? o[x] : (o[x] = {})), eff), v = at(org, k); if (v === undefined) delete n[p.at(-1)]; else n[p.at(-1)] = v }
  return eff
}
// testTraffic (owner 2026-12-02: a monitoring alert fired 16x on agent test traffic): every kit request to an env names its sender,
// <run>/<agent>, in the User-Agent (browsers, API) and a header (API only: a custom header in a browser forces CORS preflights)
export const testMark = (cfg) => { const m = cfg?.testTraffic || {}; if (m.mark === false) return null
  const id = ([process.env.KIT_RUN, process.env.CLAUDE_AGENT || process.env.KIT_AGENT].filter(Boolean).join('/') || 'main').replace(/[^\w./-]/g, '-')
  return { header: /^[A-Za-z0-9-]+$/.test(m.header || '') ? m.header : 'X-Kit-Test', id, ua: ` ${m.userAgent || 'kit-test'} (${id})` } }
// a puppeteer tab (browser.mjs openTab) gets the mark; Playwright contexts: engine-playwright.mjs markedUA
export async function markPage(page, cfg) { const m = testMark(cfg); if (m) try { await page.setUserAgent((await page.browser().userAgent()) + m.ua) } catch {} }
export const kitPin = (kit, key) =>{ const v = at(kitConfig(kit), key); return typeof v === 'number' ? v : undefined }
// a param as lib.ps1 Get-KitParam (no context): KIT_PARAM_<KEY>, a layer pin, a param pin, learned (params.learning on), else the registry default
// lib.ps1 Read-KitParamHot's small copy of the param state when built from the state as it is now (src = write time in .NET ticks | size), else null
export const paramHot = (sf, hf) => { try { const s = statSync(sf, { bigint: true }), h = JSON.parse(readFileSync(hf, 'utf8')); return h.src === `${s.mtimeNs / 100n + 621355968000000000n}|${s.size}` ? h : null } catch { return null } }
const memo = new Map(), once = (f, make) => (memo.has(f) ? memo.get(f) : memo.set(f, make()).get(f))   // one read per process (a hook)
export const kitParam = (kit, key) => {
  const env = +process.env['KIT_PARAM_' + key.replace(/\W/g, '_').toUpperCase()]; if (env) return env
  const cfg = once(`cfg|${kit}`, () => kitConfig(kit)), pin = at(cfg, key); if (typeof pin === 'number') return pin
  const p = once(`ex|${kit}`, () => readJson(join(kit, 'skills', 'crafty', 'kit.example.json'))._paths || {}), sf = join(kit, p.stateDir || '.state', p.durable?.['param-state'] || 'params.json')
  const hot = once(`hot|${sf}`, () => paramHot(sf, join(kit, p.runtimeDir || '.runtime', p.runtime?.cache || 'cache/', 'params-hot.json')))   // a moved runtime: the full read below
  const raw = hot ? '' : once(`raw|${sf}`, () => { try { return readFileSync(sf, 'utf8') } catch { return '' } })
  const st = hot || (raw.includes(`"${key}`) ? once(sf, () => { try { return JSON.parse(raw) } catch { return {} } }) : {})   // stale hot file: parse ~1.6 MB only for a key it names
  const v = st.pins?.[`${key}|`]?.value ?? ((cfg.params?.learning ?? 'on') !== 'off' ? st.byKey?.[key]?._?.value : undefined); if (typeof v === 'number') return v
  const rf = join(kit, 'skills', 'bossy', 'params.registry.json')
  return +(/default=([\d.]+)/.exec(once(rf, () => readJson(rf)).params?.[key] || '') || [])[1] || 0
}
