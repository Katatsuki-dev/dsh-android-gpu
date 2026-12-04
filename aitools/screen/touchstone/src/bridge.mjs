// 手机桥接客户端：newline-JSON 的 MCP over unix abstract socket / tcp。
// 真机来自 /var/lib/dsh-app/phone/bridge.json；测试时指向假桥接。
import net from 'node:net'
import fs from 'node:fs'

const DEFAULT_BRIDGE_JSON = '/var/lib/dsh-app/phone/bridge.json'

export class BridgeError extends Error {
  constructor(code, message, extra = {}) {
    super(message)
    this.code = code
    Object.assign(this, extra)
  }
}

/** 解析 --bridge 参数：
 *   省略        → 读 bridge.json（abstract socket 或 tcp）
 *   unix:PATH   → 指定 unix socket 路径（\0 前缀表示 abstract）
 *   tcp:HOST:PORT
 *   /path/x.json→ 指定 bridge.json
 */
export function resolveTarget(spec) {
  if (!spec) {
    const file = process.env.UCLICK_BRIDGE_JSON || DEFAULT_BRIDGE_JSON
    let cfg
    try {
      cfg = JSON.parse(fs.readFileSync(file, 'utf8'))
    } catch (e) {
      throw new BridgeError('no-bridge', `读不到手机桥接配置 ${file}（${e.code || e.message}）`)
    }
    if (typeof cfg.abstract === 'string' && cfg.abstract) {
      return { kind: 'unix', path: '\0' + cfg.abstract, token: cfg.token, label: `unix @${cfg.abstract}` }
    }
    if (Number.isInteger(cfg.tcpPort) && cfg.tcpPort > 0) {
      return { kind: 'tcp', host: '127.0.0.1', port: cfg.tcpPort, token: cfg.token, label: `tcp 127.0.0.1:${cfg.tcpPort}` }
    }
    throw new BridgeError('no-bridge', `${file} 里没有可用的 abstract 或 tcpPort`)
  }
  if (spec.startsWith('unix:')) {
    const p = spec.slice(5)
    return { kind: 'unix', path: p.startsWith('@') ? '\0' + p.slice(1) : p, token: '', label: `unix ${spec.slice(5)}` }
  }
  if (spec.startsWith('tcp:')) {
    const rest = spec.slice(4)
    const i = rest.lastIndexOf(':')
    return { kind: 'tcp', host: rest.slice(0, i), port: Number(rest.slice(i + 1)), token: '', label: spec }
  }
  if (spec.endsWith('.json')) {
    const cfg = JSON.parse(fs.readFileSync(spec, 'utf8'))
    if (cfg.abstract) return { kind: 'unix', path: '\0' + cfg.abstract, token: cfg.token, label: `unix @${cfg.abstract}` }
    return { kind: 'tcp', host: '127.0.0.1', port: cfg.tcpPort, token: cfg.token, label: spec }
  }
  return { kind: 'unix', path: spec, token: '', label: spec }
}

export class PhoneBridge {
  constructor(sock, target) {
    this.sock = sock
    this.target = target
    this.buf = ''
    this.seq = 0
    this.waiters = new Map()
    this.events = []
    this.queue = Promise.resolve()
    this.closed = false
    sock.setNoDelay?.(true)
    sock.on('data', (d) => this.#onData(d))
    sock.on('error', (e) => this.#fail(new BridgeError('socket', `桥接连接出错：${e.code || e.message}`)))
    sock.on('close', () => this.#fail(new BridgeError('closed', '桥接连接已断开')))
  }

  static connect(spec, { timeoutMs = 4000 } = {}) {
    const target = resolveTarget(spec)
    return new Promise((resolve, reject) => {
      const sock = net.connect(
        target.kind === 'unix' ? { path: target.path } : { host: target.host, port: target.port },
      )
      const timer = setTimeout(() => {
        sock.destroy()
        reject(new BridgeError('timeout', `连接 ${target.label} 超时`))
      }, timeoutMs)
      sock.once('connect', () => {
        clearTimeout(timer)
        if (target.token) sock.write(JSON.stringify({ dshPhone: 1, token: target.token }) + '\n')
        resolve(new PhoneBridge(sock, target))
      })
      sock.once('error', (e) => {
        clearTimeout(timer)
        reject(new BridgeError('connect', `连接 ${target.label} 失败：${e.code || e.message}`))
      })
    })
  }

  #onData(d) {
    this.buf += d.toString('utf8')
    let i
    while ((i = this.buf.indexOf('\n')) >= 0) {
      const line = this.buf.slice(0, i)
      this.buf = this.buf.slice(i + 1)
      if (!line.trim()) continue
      let msg
      try {
        msg = JSON.parse(line)
      } catch {
        continue
      }
      const w = msg.id != null ? this.waiters.get(msg.id) : null
      if (w) {
        this.waiters.delete(msg.id)
        w(msg)
      } else {
        this.events.push(msg)
      }
    }
  }

  #fail(err) {
    if (this.closed) return
    this.closed = true
    for (const [, w] of this.waiters) w({ error: err })
    this.waiters.clear()
  }

  #send(method, params, { timeoutMs = 90000 } = {}) {
    const id = ++this.seq
    const payload = JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n'
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.waiters.delete(id)
        reject(new BridgeError('rpc-timeout', `调用 ${method} 超过 ${timeoutMs}ms 没有回应`))
      }, timeoutMs)
      this.waiters.set(id, (msg) => {
        clearTimeout(timer)
        if (msg.error) {
          const e = msg.error
          reject(new BridgeError('rpc', e.message || String(e), { rpc: e }))
        } else {
          resolve(msg.result)
        }
      })
      if (this.closed) {
        clearTimeout(timer)
        reject(new BridgeError('closed', '桥接连接已断开'))
        return
      }
      this.sock.write(payload)
    })
  }

  async initialize() {
    const r = await this.#send('initialize', {
      protocolVersion: '2024-11-05',
      capabilities: {},
      clientInfo: { name: 'unified-click', version: '1.0.0' },
    })
    this.sock.write(JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) + '\n')
    this.serverInfo = r?.serverInfo || null
    return r
  }

  /** 串行调用：桥接 parallelLimit 为 1，这里排队避免自相打架 */
  callTool(name, args = {}, opts = {}) {
    const run = () => this.#send('tools/call', { name, arguments: args }, opts)
    const p = this.queue.then(run, run)
    this.queue = p.catch(() => {})
    return p
  }

  close() {
    this.closed = true
    try {
      this.sock.end()
      this.sock.destroy()
    } catch {}
  }
}

/** tools/call 结果 → { text, json, images, isError } */
export function unwrap(result) {
  const content = Array.isArray(result?.content) ? result.content : []
  const texts = content.filter((c) => c?.type === 'text' && typeof c.text === 'string').map((c) => c.text)
  const images = content.filter((c) => c?.type === 'image' && typeof c.data === 'string').map((c) => c.data)
  const text = texts.join('\n')
  let json = null
  const t = text.trim()
  if (t.startsWith('{') || t.startsWith('[')) {
    try {
      json = JSON.parse(t)
    } catch {}
  }
  return { text, json, images, isError: result?.isError === true, raw: result }
}
