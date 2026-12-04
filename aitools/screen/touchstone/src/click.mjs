// 统一点击核心：寻址 → 注入 → 效果核验 → 失败换注入重试一次。
import { PhoneBridge, BridgeError } from './bridge.mjs'
import { parseScreen, matchElements, describeElement, ScreenUnavailable } from './screen.mjs'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

export const INJECTORS = ['accessibility', 'input']

function injectorOrder(requested) {
  if (requested === 'accessibility' || requested === 'input') {
    return [requested, ...INJECTORS.filter((x) => x !== requested)]
  }
  return [...INJECTORS]
}

export async function readScreen(bridge, { image = false } = {}) {
  const res = await bridge.callTool('screen', image ? { detail: true, image: true } : { detail: true })
  return parseScreen(res, {})
}

// 常见真机分辨率（横竖都列）。只在这里面挑，别靠长宽比瞎造不存在的尺寸。
const STD_SIZES = [
  [720, 1280], [720, 1600], [1080, 1920], [1080, 2160], [1080, 2340], [1080, 2400],
  [1170, 2532], [1200, 1920], [1220, 2712], [1240, 2772], [1260, 2800], [1284, 2778],
  [1320, 2868], [1440, 2560], [1440, 3120], [1440, 3200], [1600, 2560], [1700, 2800],
  [1920, 1200], [2048, 1536], [2160, 1080], [2340, 1080], [2400, 1080], [2532, 1170],
  [2560, 1600], [2712, 1220], [2800, 1260], [2880, 1440], [3200, 1440], [3840, 2160],
]

/** 点位落在哪个元素里（取面积最小的那个 = 最内层） */
export function elementAt(screenData, x, y) {
  let best = null
  let bestArea = Infinity
  for (const el of screenData.elements) {
    const b = el.bounds
    if (!b) continue
    if (x < b.x1 || x > b.x2 || y < b.y1 || y > b.y2) continue
    const area = Math.max(1, b.w) * Math.max(1, b.h)
    if (area < bestArea) {
      bestArea = area
      best = el
    }
  }
  return best
}

/** 推设备分辨率：截图是等比的缩小版，拿「长宽比 + 已知最大坐标」在标准分辨率里挑一个最近的小的 */
export function inferDeviceSize(screenData, override) {
  if (override) return override
  const shot = screenData?.imageSize
  if (!shot) return null
  const ratio = shot.w / shot.h
  let maxX = 0
  let maxY = 0
  for (const el of screenData.elements) {
    const b = el.bounds
    if (!b) continue
    maxX = Math.max(maxX, b.x2, b.x1)
    maxY = Math.max(maxY, b.y2, b.y1)
  }
  const fits = []
  for (const [w, h] of STD_SIZES) {
    if (Math.abs(w / h - ratio) > 0.02) continue // 长宽比对不上截图，跳过
    if (w < maxX || h < maxY) continue // 装不下树里出现过的坐标
    fits.push({ w, h })
  }
  if (!fits.length) return null
  fits.sort((a, b) => a.w * a.h - b.w * b.h)
  const best = fits[0]
  return { ...best, inferred: true, candidates: fits.length }
}

/** 设备像素 → 截图像素 */
export function deviceToShot(coord, shot, deviceSize) {
  if (!shot || !deviceSize) return null
  return {
    x: Math.round((coord.x * shot.w) / deviceSize.w),
    y: Math.round((coord.y * shot.h) / deviceSize.h),
  }
}

function resolveTarget(screenData, opts) {
  if (opts.mode === 'coord') {
    const deviceSize = inferDeviceSize(screenData, opts.deviceSize)
    const inside = elementAt(screenData, opts.x, opts.y)
    return {
      ok: true,
      element: inside || null,
      target: {
        mode: 'coord',
        x: opts.x,
        y: opts.y,
        screen: screenData.screen,
        deviceSize,
        imageSize: screenData.imageSize,
        inside: inside ? describeElement(inside) : null,
      },
    }
  }
  const { hits, picked } = matchElements(screenData, opts)
  if (!picked) {
    return {
      ok: false,
      reason: hits.length ? `第 ${opts.nth + 1} 个匹配不存在（共 ${hits.length} 个）` : `屏幕上没有匹配「${opts.text}」的元素`,
      target: { mode: 'element', text: opts.text, hits: hits.length },
    }
  }
  return {
    ok: true,
    target: {
      mode: 'element',
      text: opts.text,
      matched: describeElement(picked),
      id: picked.id,
      bounds: picked.bounds,
      hits: hits.length,
      index: hits.indexOf(picked),
      screen: screenData.screen,
    },
    element: picked,
  }
}

async function tapAccessibility(bridge, screenData, element, coord, opts) {
  if (element && !coord) {
    const res = await bridge.callTool('tap', { screen: screenData.screen, id: element.id })
    const txt = res?.content?.find?.((c) => c.type === 'text')?.text || ''
    if (res?.isError) throw new BridgeError('tap', txt || '无障碍点击失败')
    return { detail: txt.slice(0, 120) }
  }
  if (!screenData.screen) throw new BridgeError('tap', '没有可用的屏幕号，坐标点击做不了')

  const inside = element || elementAt(screenData, coord.x, coord.y)

  // 点落在某个元素里 → 直接按它的编号点。零坐标换算，也不需要 Shizuku。
  if (inside && !opts.exactPoint && opts.coordSpace !== 'shot') {
    const res = await bridge.callTool('tap', { screen: screenData.screen, id: inside.id })
    const txt = res?.content?.find?.((c) => c.type === 'text')?.text || ''
    if (res?.isError) throw new BridgeError('tap', txt || '无障碍点击失败')
    return { detail: `坐标落在元素 [${inside.id}] 内，按编号点击：${txt.slice(0, 80)}` }
  }

  // 纯坐标（空白处 / --exact-point）：把设备像素换算成截图像素再点
  const shot = screenData.imageSize
  const deviceSize = inferDeviceSize(screenData, opts.deviceSize)
  let point = coord
  let note = ''
  if (opts.coordSpace === 'shot') {
    note = '按截图像素原样点击'
  } else if (shot && deviceSize) {
    const sameSpace = deviceSize.w <= shot.w * 1.02 && deviceSize.h <= shot.h * 1.02
    if (!sameSpace) {
      point = deviceToShot(coord, shot, deviceSize)
      note = `设备像素 ${coord.x},${coord.y} → 截图像素 ${point.x},${point.y}（按 ${deviceSize.w}×${deviceSize.h}${deviceSize.inferred ? ' 推断' : ''}）`
    }
  } else if (shot && (coord.x > shot.w || coord.y > shot.h)) {
    throw new BridgeError(
      'coord-space',
      `坐标 ${coord.x},${coord.y} 超出截图像素（${shot.w}×${shot.h}），又推不出设备分辨率；加 --device-size WxH`,
    )
  }

  try {
    const res = await bridge.callTool('tap_xy', {
      observation: screenData.screen,
      x: point.x,
      y: point.y,
      action: 'tap',
    })
    const txt = res?.content?.find?.((c) => c.type === 'text')?.text || ''
    if (res?.isError) throw new BridgeError('tap', txt || '无障碍坐标点击失败')
    return { detail: `${note ? note + ' · ' : ''}${txt.slice(0, 100)}`, point }
  } catch (e) {
    if (inside) {
      const res = await bridge.callTool('tap', { screen: screenData.screen, id: inside.id })
      const txt = res?.content?.find?.((c) => c.type === 'text')?.text || ''
      if (res?.isError) throw new BridgeError('tap', `${e.message}；按元素 [${inside.id}] 也没点成：${txt.slice(0, 60)}`)
      return { detail: `${e.message} → 改按元素 [${inside.id}] 点击` }
    }
    throw e
  }
}

async function tapInput(bridge, element, coord, opts) {
  const p = element?.bounds ? { x: element.bounds.cx, y: element.bounds.cy } : coord
  if (!p) throw new BridgeError('no-coord', '拿不到坐标（元素没有 bounds），InputManager 注入做不了')
  const cmd = `input tap ${Math.round(p.x)} ${Math.round(p.y)}`
  const res = await bridge.callTool(
    'android_shell',
    { command: cmd, timeout_ms: opts.shellTimeoutMs },
    { timeoutMs: opts.shellTimeoutMs + 5000 },
  )
  const txt = res?.content?.find?.((c) => c.type === 'text')?.text || ''
  if (res?.isError) throw new BridgeError('shell', txt || 'InputManager 注入失败')
  return { detail: cmd }
}

async function inject(bridge, injector, screenData, element, coord, opts) {
  if (injector === 'accessibility') return tapAccessibility(bridge, screenData, element, coord, opts)
  return tapInput(bridge, element, coord, opts)
}

/** 点击后轮询核验。
 *  只有「变化出现、并且在 stabilityMs 后仍然存在」才算 changed=true ——
 *  单纯的水波纹/按压高亮会自己散掉，不能当成命中。 */
async function verifyAfter(bridge, baseline, opts) {
  const wantImage = opts.verify === 'image' || opts.verify === 'both'
  const deadline = Date.now() + opts.timeoutMs
  let last = null
  let sawTransient = false
  const t0 = Date.now()
  if (opts.settleMs > 0) await sleep(opts.settleMs)
  for (;;) {
    try {
      last = await readScreen(bridge, { image: wantImage })
    } catch (e) {
      if (e instanceof ScreenUnavailable) {
        return { changed: null, unverifiable: true, reason: e.message, waitedMs: Date.now() - t0, after: null }
      }
      throw e
    }
    const treeChanged = last.treeHash !== baseline.treeHash
    const imageChanged = wantImage && baseline.imageHash && last.imageHash ? last.imageHash !== baseline.imageHash : null
    const differs =
      opts.verify === 'image' ? imageChanged === true : opts.verify === 'tree' ? treeChanged : treeChanged || imageChanged === true

    if (differs) {
      // 稳定性复核：等一小会儿再读一次，回落就说明是瞬时高亮
      const candidate = { treeHash: last.treeHash, imageHash: last.imageHash }
      await sleep(opts.stabilityMs)
      let confirm
      try {
        confirm = await readScreen(bridge, { image: wantImage })
      } catch {
        confirm = null
      }
      const stillChanged =
        confirm &&
        (opts.verify === 'image'
          ? confirm.imageHash !== baseline.imageHash
          : opts.verify === 'tree'
            ? confirm.treeHash !== baseline.treeHash
            : confirm.treeHash !== baseline.treeHash || confirm.imageHash !== baseline.imageHash)
      if (stillChanged) {
        return {
          changed: true,
          treeChanged: confirm.treeHash !== baseline.treeHash,
          imageChanged: wantImage ? confirm.imageHash !== baseline.imageHash : null,
          waitedMs: Date.now() - t0,
          after: { treeHash: confirm.treeHash, imageHash: confirm.imageHash },
          transient: sawTransient,
        }
      }
      sawTransient = true
      last = confirm || last
      void candidate
    }
    if (Date.now() >= deadline) break
    await sleep(opts.pollMs)
  }
  return {
    changed: false,
    treeChanged: false,
    imageChanged: wantImage ? false : null,
    transient: sawTransient,
    waitedMs: Date.now() - t0,
    after: last ? { treeHash: last.treeHash, imageHash: last.imageHash } : null,
  }
}

export function normalizeOptions(raw = {}) {
  const opts = {
    mode: raw.mode || (raw.x != null && raw.y != null ? 'coord' : 'element'),
    text: raw.text ?? null,
    exact: !!raw.exact,
    regex: !!raw.regex,
    nth: Number.isInteger(raw.nth) ? raw.nth : 0,
    x: raw.x != null ? Number(raw.x) : null,
    y: raw.y != null ? Number(raw.y) : null,
    inject: raw.inject || 'auto',
    verify: raw.verify || 'tree',
    timeoutMs: raw.timeoutMs ?? 2500,
    pollMs: raw.pollMs ?? 200,
    settleMs: raw.settleMs ?? 150,
    stabilityMs: raw.stabilityMs ?? 450,
    shellTimeoutMs: raw.shellTimeoutMs ?? 20000,
    bridge: raw.bridge,
    deviceSize: raw.deviceSize
      ? typeof raw.deviceSize === 'string'
        ? (() => {
            const m = /^(\d+)\s*[x×*]\s*(\d+)$/i.exec(raw.deviceSize)
            if (!m) throw new Error(`--device-size 写法应为 1220x2712，收到 ${raw.deviceSize}`)
            return { w: Number(m[1]), h: Number(m[2]) }
          })()
        : raw.deviceSize
      : null,
    coordSpace: raw.coordSpace || 'device',
    exactPoint: !!raw.exactPoint,
    restoreIfUnhit: raw.restoreIfUnhit !== false,
  }
  if (opts.mode === 'coord') {
    if (!Number.isFinite(opts.x) || !Number.isFinite(opts.y)) throw new Error('坐标寻址需要 --x 和 --y')
  } else if (!opts.text) {
    throw new Error('元素寻址需要 --text（或 --desc/--any）')
  }
  if (!['auto', 'accessibility', 'input'].includes(opts.inject)) throw new Error(`未知的注入方式：${opts.inject}`)
  if (!['tree', 'image', 'both'].includes(opts.verify)) throw new Error(`未知的核验方式：${opts.verify}`)
  if (opts.verify !== 'tree' && opts.mode === 'coord') {
    // 坐标点击必须带截图才能拿到 observation，这里强制要求 image
  }
  return opts
}

/**
 * 主入口。
 * 返回：{ ok, changed, verdict, target, hit, attempts, elapsedMs, before, after, notes }
 * ok=false 表示「工具没能做出可信判断」（元素没找到 / 屏幕读不到 / 桥接连不上），
 * 与 changed=false（点了、也核验了、界面没变 = 未命中）严格区分。
 */
export async function unifiedClick(rawOptions) {
  const opts = normalizeOptions(rawOptions)
  const started = Date.now()
  const result = {
    ok: false,
    changed: null,
    verdict: null,
    target: null,
    hit: null,
    attempts: [],
    elapsedMs: 0,
    before: null,
    after: null,
    notes: [],
  }

  let bridge
  try {
    bridge = await PhoneBridge.connect(opts.bridge)
    await bridge.initialize()
  } catch (e) {
    result.verdict = '桥接不可用'
    result.notes.push(e.message)
    result.elapsedMs = Date.now() - started
    return result
  }

  try {
    // 基线：坐标点击和无障碍坐标点击都要求有 observation，因此按需带截图
    const wantImage = opts.verify !== 'tree' || opts.mode === 'coord'
    let baseline
    try {
      baseline = await readScreen(bridge, { image: wantImage })
    } catch (e) {
      result.verdict = '屏幕不可用'
      result.notes.push(e.message)
      result.elapsedMs = Date.now() - started
      return result
    }
    const resolved = resolveTarget(baseline, opts)
    result.target = resolved.target
    if (!resolved.ok) {
      result.verdict = '元素未找到'
      result.notes.push(resolved.reason)
      result.elapsedMs = Date.now() - started
      return result
    }

    const coord = opts.mode === 'coord' ? { x: opts.x, y: opts.y } : null
    const order = injectorOrder(opts.inject)

    const STALE = /不可用|重新查看屏幕|stale|不可点击|not available/i

    for (const injector of order) {
      // 元素编号只在一屏内有效；读屏到点击之间界面刷新会让编号失效，
      // 遇到「目标不可用」就重读一次再点，而不是直接判失败
      for (let retry = 0; retry < 2; retry++) {
        const attempt = { injector, retry, ok: false, changed: null, elapsedMs: 0, error: null, detail: null }
        const t0 = Date.now()
        let screenData
        try {
          screenData = await readScreen(bridge, { image: wantImage })
        } catch (e) {
          attempt.error = e.message
          attempt.elapsedMs = Date.now() - t0
          result.attempts.push(attempt)
          break
        }
        let element = null
        if (opts.mode === 'element') {
          const r2 = resolveTarget(screenData, opts)
          if (!r2.ok) {
            attempt.error = r2.reason
            attempt.elapsedMs = Date.now() - t0
            result.attempts.push(attempt)
            break
          }
          element = r2.element
          result.target = { ...r2.target, matched: describeElement(element) }
        }
        result.before = {
          treeHash: screenData.treeHash,
          imageHash: screenData.imageHash,
          elements: screenData.elements.length,
          screen: screenData.screen,
        }

        try {
          const meta = await inject(bridge, injector, screenData, element, coord, opts)
          attempt.ok = true
          attempt.detail = meta.detail
        } catch (e) {
          attempt.error = e.message
          attempt.elapsedMs = Date.now() - t0
          result.attempts.push(attempt)
          if (retry === 0 && STALE.test(String(e.message))) {
            await sleep(120)
            continue // 界面刷新导致编号失效：重读后重点一次
          }
          break
        }

        const v = await verifyAfter(bridge, screenData, { ...opts })
        attempt.changed = v.changed
        attempt.waitedMs = v.waitedMs
        attempt.treeChanged = v.treeChanged
        attempt.imageChanged = v.imageChanged ?? null
        attempt.transient = v.transient === true
        attempt.elapsedMs = Date.now() - t0
        if (v.unverifiable) attempt.error = `点击后读不到屏幕：${v.reason}`
        if (v.after) result.after = v.after
        result.attempts.push(attempt)

        if (v.changed === true) {
          result.ok = true
          result.changed = true
          result.verdict = '命中'
          result.hit = {
            injector,
            mode: opts.mode,
            elapsedMs: attempt.elapsedMs,
            waitedMs: v.waitedMs,
            retries: retry,
            detail: attempt.detail,
          }
          result.elapsedMs = Date.now() - started
          return result
        }
        if (v.unverifiable) {
          result.ok = false
          result.changed = null
          result.verdict = '核验不可用'
          result.notes.push(attempt.error)
          result.elapsedMs = Date.now() - started
          return result
        }
        break // 点了且核验为无变化 → 换下一种注入
      }
    }

    const injected = result.attempts.filter((a) => a.ok).length
    if (!injected) {
      // 一次都没真正点下去（桥接拒绝、坐标空间不对、Shizuku 没开…）：这是「注入不可用」，
      // 不是「点了但没变化」，不能报成 未命中，更不能报成成功
      result.ok = false
      result.changed = null
      result.verdict = '注入不可用'
      result.notes.push(...result.attempts.map((a) => `${a.injector}: ${a.error}`).filter(Boolean))
      result.elapsedMs = Date.now() - started
      return result
    }
    result.ok = true
    result.changed = false
    result.verdict = '未命中'
    result.notes.push(...result.attempts.filter((a) => !a.ok).map((a) => `${a.injector} 没能注入：${a.error}`))
    if (result.attempts.some((a) => a.transient)) result.notes.push('只出现瞬时高亮，界面最终回到点击前的状态')
    result.elapsedMs = Date.now() - started
    return result
  } finally {
    bridge.close()
  }
}

/** 人话报告（一行） */
export function summarize(result) {
  if (!result.ok) {
    const why = result.notes?.[0] ? `：${result.notes[0]}` : ''
    return `${result.verdict}${why} · ${result.elapsedMs}ms · 界面变化 ${result.changed === null ? '未知' : result.changed}`
  }
  if (result.changed) {
    const h = result.hit
    return `命中：${h.injector} · ${h.elapsedMs}ms · 界面变化 true（核验等待 ${h.waitedMs}ms）`
  }
  const tried = result.attempts.map((a) => `${a.injector}${a.ok ? '' : '×'}`).join('、')
  return `未命中：${tried} 各试一次 · ${result.elapsedMs}ms · 界面变化 false`
}
