// 假手机桥接：newline-JSON 的 MCP server，用来离线验证统一点击的寻址/注入/核验/降级逻辑。
// 场景通过 scenario 控制：
//   ok        正常：点到文件条目会改变界面（选中态），点空白不变
//   acc-broken 无障碍 tap/tap_xy 静默无效，只有 InputManager（android_shell input tap）生效
//   silent    所有注入都「成功返回」但界面完全不动 —— 最容易被误判为成功的情形
//   nobounds  屏幕树不带坐标，InputManager 拿不到坐标
import net from 'node:net'
import fs from 'node:fs'
import crypto from 'node:crypto'

const FILES = [
  { id: 3, label: '报告.txt', bounds: { x1: 110, y1: 300, x2: 900, y2: 360 }, file: true },
  { id: 4, label: '照片.jpg', bounds: { x1: 110, y1: 380, x2: 900, y2: 440 }, file: true },
  { id: 5, label: '仅描述入口', bounds: { x1: 110, y1: 460, x2: 900, y2: 520 }, file: true, descOnly: true },
  // 只有落在设备像素空间才够得着的条目（截图被等比降采样到 1300×585）
  { id: 7, label: '大屏文件.txt', bounds: { x1: 2100, y1: 950, x2: 2500, y2: 1150 }, file: true },
]

export function createFakeBridge({ scenario = 'ok', screenOn = true, shotSize = { w: 1300, h: 585 }, deviceSize = { w: 2712, h: 1220 } } = {}) {
  const state = { selected: null, taps: 0, scenario, screenOn, rippleUntil: 0 }

  function renderElements() {
    const ripple = state.scenario === 'ripple' && Date.now() < state.rippleUntil
    const showPoint = scenario !== 'nobounds'
    const pt = (r) => (showPoint ? ` @${Math.round((r.x1 + r.x2) / 2)},${Math.round((r.y1 + r.y2) / 2)}` : '')
    // 真机格式：屏幕 s1 · 应用 · 竖屏 · 共 N 项 / [id] 类型 标签 @x,y
    const lines = ['屏幕 s1 · 文件选择器 · 竖屏 · 键盘收起 · 共 9 项', '中部']
    lines.push(`  [1] 返回 @50,50`)
    lines.push(`  [2] 列表 @500,230`)
    lines.push(`    [6] 文本 空白区${pt({ x1: 110, y1: 900, x2: 900, y2: 980 })}`)
    for (const f of FILES) {
      const mark = state.selected === f.label ? ' 已选中' : ''
      lines.push(`    [${f.id}] ${f.descOnly && !showPoint ? '文本' : '文本'} ${f.label}${mark}${pt(f.bounds)}`)
    }
    lines.push(`  [9] 文本 已选择 ${state.selected ?? '无'} @500,940`)
    if (ripple) lines.push('  [10] 按下高亮 @500,330')
    return lines
  }

  function screenText() {
    if (!state.screenOn) return '手机操控被系统中断（熄屏或无障碍断开），本轮不再执行手机动作'
    return renderElements().join('\n')
  }

  function treeSig() {
    const t = renderElements()
      .map((l) => l.replace(/\b\d{1,2}:\d{2}\b/g, '').replace(/\s+/g, ' ').trim())
      .join('\n')
    return crypto.createHash('sha256').update(t).digest('hex')
  }

  function pickByPoint(x, y) {
    for (const f of FILES) {
      const r = f.bounds
      if (x >= r.x1 && x <= r.x2 && y >= r.y1 && y <= r.y2) return f
    }
    return null
  }

  function pickById(id) {
    for (const f of FILES) if (f.id === id) return f
    return null
  }

  function applyTap(file) {
    state.taps++
    if (state.scenario === 'ripple') {
      state.rippleUntil = Date.now() + 250 // 只亮 250ms 的水波纹
      return '已点击'
    }
    if (state.scenario === 'silent') return '已点击'
    if (!file) return '已点击'
    state.selected = file.label
    return '已点击'
  }

  const SHOT = shotSize
  const DEV = deviceSize
  const shotToDevice = (x, y) => ({ x: Math.round((x * DEV.w) / SHOT.w), y: Math.round((y * DEV.h) / SHOT.h) })
  function pngHeader(w, h) {
    const b = Buffer.alloc(33)
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(b, 0)
    b.writeUInt32BE(13, 8)
    b.write('IHDR', 12, 'ascii')
    b.writeUInt32BE(w, 16)
    b.writeUInt32BE(h, 20)
    return b
  }

  function content(text, withImage) {
    const c = [{ type: 'text', text }]
    if (withImage) {
      const head = pngHeader(SHOT.w, SHOT.h)
      const tail = Buffer.from(treeSig(), 'utf8')
      const data = Buffer.concat([head, tail]).toString('base64')
      c.push({ type: 'image', mimeType: 'image/png', data })
    }
    return { content: c }
  }

  function handle(msg) {
    const { id, method, params } = msg
    if (method === 'initialize') {
      return { jsonrpc: '2.0', id, result: { protocolVersion: '2024-11-05', capabilities: { tools: {} }, serverInfo: { name: 'fake-phone', version: '0' } } }
    }
    if (method === 'notifications/initialized') return null
    if (method === 'tools/list') {
      return { jsonrpc: '2.0', id, result: { tools: ['screen', 'tap', 'tap_xy', 'android_shell', 'key'].map((n) => ({ name: n, inputSchema: { type: 'object' } })) } }
    }
    if (method === 'tools/call') {
      const name = params?.name
      const a = params?.arguments || {}
      if (name === 'screen') {
        if (!state.screenOn) return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: screenText() }], isError: true } }
        return { jsonrpc: '2.0', id, result: content(screenText(), a.image === true) }
      }
      if (name === 'tap') {
        if (state.scenario === 'dead' && Number(a.id) === 2) {
          return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: '[2] 是列表本身，不能点。看更多用 scroll。' }], isError: true } }
        }
        if (state.scenario === 'stale' && !state.staleUsed) {
          state.staleUsed = true
          return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: `目标 [${a.id}] 当前不可用，没有发起点击；请重新查看屏幕。` }], isError: true } }
        }
        const file = pickById(a.id)
        if (state.scenario === 'acc-broken') return { jsonrpc: '2.0', id, result: content('已点击') }
        return { jsonrpc: '2.0', id, result: content(applyTap(file)) }
      }
      if (name === 'tap_xy') {
        const d = shotToDevice(a.x, a.y) // 真机就是这个换算：截图坐标 → 设备坐标
        const file = pickByPoint(d.x, d.y)
        if (state.scenario === 'acc-broken') return { jsonrpc: '2.0', id, result: content('已点击') }
        return { jsonrpc: '2.0', id, result: content(applyTap(file)) }
      }
      if (name === 'android_shell') {
        if (state.scenario === 'noinput' || state.scenario === 'dead') {
          return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: '{"ok":false,"started":false,"errorCode":"shizukuMissing"}' }], isError: true } }
        }
        const m = /^input tap (\d+) (\d+)$/.exec(String(a.command || '').trim())
        if (!m) return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: '拒绝：只支持 input tap' }], isError: true } }
        const file = pickByPoint(+m[1], +m[2])
        const out = applyTap(file)
        return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: `$ ${a.command}\n${out}\n[exit 0]` }] } }
      }
      if (name === 'key') return { jsonrpc: '2.0', id, result: content('已返回') }
      return { jsonrpc: '2.0', id, error: { code: -32601, message: `未知工具 ${name}` } }
    }
    if (id != null) return { jsonrpc: '2.0', id, error: { code: -32601, message: '未知方法' } }
    return null
  }

  const socks = new Set()
  const server = net.createServer((sock) => {
    socks.add(sock)
    sock.setNoDelay(true)
    let buf = ''
    sock.on('data', (d) => {
      buf += d.toString('utf8')
      let i
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i)
        buf = buf.slice(i + 1)
        if (!line.trim()) continue
        let msg
        try {
          msg = JSON.parse(line)
        } catch {
          continue
        }
        if (msg.dshPhone) continue // 握手行
        const reply = handle(msg)
        if (reply) sock.write(JSON.stringify(reply) + '\n')
      }
    })
    sock.on('error', () => {})
    sock.on('close', () => socks.delete(sock))
  })

  return {
    state,
    listen(socketPath) {
      try {
        fs.unlinkSync(socketPath)
      } catch {}
      return new Promise((resolve) => server.listen(socketPath, () => resolve(socketPath)))
    },
    close() {
      for (const s of socks) s.destroy()
      return new Promise((r) => server.close(r))
    },
  }
}
