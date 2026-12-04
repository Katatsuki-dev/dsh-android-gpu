#!/usr/bin/env node
// uclick-adb：把 adb 包成和手机桥接一样的协议（newline-JSON 的 MCP），
// 让 uclick 在没有 dsh-go 手机桥接的机器上也能用（只要能 adb）。
//
//   uclick-adb --port 17321 [--serial 1234567] [--adb "adb"]
//   uclick --bridge tcp:127.0.0.1:17321 --text "报告.txt"
//
// 只提供 InputManager 那一路（adb shell input tap）；元素编号点击会先换算成坐标。
import net from 'node:net'
import { spawnSync } from 'node:child_process'

function parseArgs(argv) {
  const o = { port: 17321, serial: null, adb: process.env.UCLICK_ADB || 'adb' }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--port') o.port = Number(argv[++i])
    else if (a === '--serial') o.serial = argv[++i]
    else if (a === '--adb') o.adb = argv[++i]
    else if (a === '-h' || a === '--help') o.help = true
  }
  return o
}

const args = parseArgs(process.argv.slice(2))
if (args.help) {
  process.stdout.write('uclick-adb --port 17321 [--serial S] [--adb "adb"]  →  127.0.0.1:17321\n')
  process.exit(0)
}

function runAdb(argvList, { timeout = 20000 } = {}) {
  const base = args.adb.includes(' ') ? ['sh', ['-c', args.adb + ' "$@"', 'adb'].concat(argvList)] : [args.adb, argvList]
  const serial = args.serial ? ['-s', args.serial] : []
  const r = spawnSync(base[0], serial.concat(base[1]), { encoding: 'utf8', timeout })
  return { code: r.status, out: r.stdout || '', err: r.stderr || '', timeout: r.error?.code === 'ETIMEDOUT' }
}

const DUMP = '/sdcard/_uclick_dump.xml'

function xmlToScreen() {
  const dump = runAdb(['shell', `uiautomator dump ${DUMP} >/dev/null 2>&1; echo done`])
  if (dump.code !== 0) return { error: `uiautomator dump 失败：${(dump.err || dump.out).trim().slice(0, 200)}` }
  const cat = runAdb(['shell', `cat ${DUMP}`])
  const xml = cat.out
  if (!xml.includes('<hierarchy')) return { error: `读不到窗口转储：${(cat.err || cat.out).trim().slice(0, 160)}` }

  const nodes = []
  for (const m of xml.matchAll(/<node\b([^>]*?)\/?>/g)) {
    const attrs = m[1]
    const get = (k) => {
      const r = new RegExp(`${k}="([^"]*)"`).exec(attrs)
      return r ? r[1] : ''
    }
    const bounds = /bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"/.exec(attrs)
    if (!bounds) continue
    const label = (get('text') || get('content-desc') || '').replace(/\s+/g, ' ').trim()
    if (!label) continue
    const [x1, y1, x2, y2] = bounds.slice(1).map(Number)
    if (x2 <= x1 || y2 <= y1) continue
    nodes.push({ label, x1, y1, x2, y2, cx: Math.round((x1 + x2) / 2), cy: Math.round((y1 + y2) / 2) })
  }
  const lines = [`屏幕 s1 · adb · 共 ${nodes.length} 项`]
  nodes.forEach((n, i) => lines.push(`  [${i + 1}] 文本 ${n.label} @${n.cx},${n.cy}`))
  return { text: lines.join('\n'), nodes }
}

let cache = { nodes: [] }

function handle(msg) {
  const { id, method, params } = msg
  if (method === 'initialize') {
    return { jsonrpc: '2.0', id, result: { protocolVersion: '2024-11-05', capabilities: { tools: {} }, serverInfo: { name: 'uclick-adb', version: '1.0.0' } } }
  }
  if (method === 'notifications/initialized') return null
  if (method === 'tools/list') {
    return {
      jsonrpc: '2.0',
      id,
      result: { tools: ['screen', 'tap', 'tap_xy', 'android_shell'].map((n) => ({ name: n, inputSchema: { type: 'object' } })) },
    }
  }
  if (method !== 'tools/call') return id != null ? { jsonrpc: '2.0', id, error: { code: -32601, message: '未知方法' } } : null

  const name = params?.name
  const a = params?.arguments || {}
  const text = (t, isError) => ({ jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: t }], isError: !!isError } })

  if (name === 'screen') {
    const s = xmlToScreen()
    if (s.error) return text(s.error, true)
    cache = { nodes: s.nodes, screen: 's1' }
    return text(s.text)
  }
  if (name === 'tap') {
    const n = cache.nodes[(Number(a.id) || 0) - 1]
    if (!n) return text(`目标 [${a.id}] 当前不可用，没有发起点击；请重新查看屏幕。`, true)
    const r = runAdb(['shell', `input tap ${n.cx} ${n.cy}`])
    return r.code === 0 ? text(`已点击 ${n.cx},${n.cy}`) : text(`input tap 失败：${r.err.trim()}`, true)
  }
  if (name === 'tap_xy') {
    const r = runAdb(['shell', `input tap ${Math.round(a.x)} ${Math.round(a.y)}`])
    return r.code === 0 ? text(`已点击 ${a.x},${a.y}`) : text(`input tap 失败：${r.err.trim()}`, true)
  }
  if (name === 'android_shell') {
    const r = runAdb(['shell', String(a.command || '')], { timeout: Number(a.timeout_ms) || 20000 })
    return text(`${r.out}${r.err}${r.timeout ? '\n[超时]' : ''}`.trim() || '[无输出]', r.code !== 0)
  }
  return text(`未知工具 ${name}`, true)
}

const server = net.createServer((sock) => {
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
      if (msg.dshPhone) continue // 兼容桥接握手行
      const reply = handle(msg)
      if (reply) sock.write(JSON.stringify(reply) + '\n')
    }
  })
  sock.on('error', () => {})
})

server.listen(args.port, '127.0.0.1', () => {
  process.stdout.write(`uclick-adb 已监听 127.0.0.1:${args.port}（adb: ${args.adb}${args.serial ? ` -s ${args.serial}` : ''}）\n`)
})
