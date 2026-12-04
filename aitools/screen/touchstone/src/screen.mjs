// UI 树解析、签名（哈希）与元素匹配。
import crypto from 'node:crypto'

export class ScreenUnavailable extends Error {
  constructor(message) {
    super(message)
    this.code = 'screen-unavailable'
  }
}

const OCCUPIED_HINTS = ['占用', '被另一个对话使用', '手机操控', '熄屏', '无障碍断开', '中断', 'handoff', '未开启']

/** 截屏结果 → { screen, elements: [{ids, id, text, bounds, line}], lines, treeHash, imageHash, imageCount } */
export function parseScreen(result, { ignorePatterns = [] } = {}) {
  const content = Array.isArray(result?.content) ? result.content : []
  const textBlocks = content.filter((c) => c?.type === 'text' && typeof c.text === 'string').map((c) => c.text)
  const images = content.filter((c) => c?.type === 'image' && typeof c.data === 'string').map((c) => c.data)
  const raw = textBlocks.join('\n')
  const lines = raw.split('\n').map((s) => s.replace(/\s+$/, '')).filter((s) => s.length)

  if (!raw.trim()) throw new ScreenUnavailable('屏幕树是空的（没有返回任何内容）')
  const hint = OCCUPIED_HINTS.find((h) => raw.includes(h))
  if (hint && !/\[\d+\]/.test(raw)) throw new ScreenUnavailable(raw.trim().slice(0, 160))

  // 表头：屏幕 s81 · Local Dream · 竖屏 · 键盘收起 · 共 12 项
  let screen = null
  let appName = null
  const head = lines.find((l) => /屏幕\s*[sb]\d+/.test(l)) || lines[0]
  if (head) {
    const m = /屏幕\s*([sb]\d+)/.exec(head) || /^\s*([sb]\d+)\b/.exec(head)
    if (m) screen = m[1]
    const seg = head.split('·').map((x) => x.trim())
    if (seg.length > 1 && seg[1]) appName = seg[1]
  }

  const elements = []
  for (const line of lines) {
    if (!/\[\d+\]/.test(line)) continue
    // 真机常在一条行里并排放多个元素：[2] 文本 a @x,y   [3] 文本 b @x,y
    // 紧挨着的 [2][3] 视为同一元素的多重编号
    const chunks = line.split(/\s+(?=(?:[+⚠]?\s*\[\d+\]))/)
    for (const chunk of chunks) {
      const ids = [...chunk.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1]))
      if (!ids.length) continue
      const rest = chunk.replace(/^[^[]*/, '').replace(/^(?:\[\d+\]\s*)+/, '').trim()
      const { point, rest: noPoint } = splitPoint(rest)
      const { type, label } = splitType(noPoint)
      elements.push({
        ids,
        id: ids[0],
        type,
        text: label,
        raw: rest,
        hay: `${label} ${noPoint}`.trim(),
        bounds: point,
        line: chunk.trim(),
      })
    }
  }

  // 只对元素行取签名：表头里的「屏幕 s133」每次读屏都会变号，算进去就永远“有变化”
  const elementLines = elements.map((e) => e.line)
  const treeHash = hashTree(elementLines.length ? elementLines : lines.map((l) => l.replace(/\b[sb]\d+\b/g, '')))
  const imageHash = images.length ? sha256(images[0]) : null
  const imageSize = images.length ? imagePixels(images[0]) : null
  return { screen, appName, elements, lines, treeHash, imageHash, imageSize, imageCount: images.length, raw }
}

/** `文本 @610,1356` → 点坐标；同时兼容矩形写法 */
export function splitPoint(rest) {
  let m = /@\s*(-?\d+)\s*,\s*(-?\d+)\s*$/.exec(rest)
  if (m) return { point: rect(+m[1], +m[2], +m[1], +m[2]), rest: rest.slice(0, m.index).trim() }
  const b = parseBounds(rest)
  if (b) return { point: b, rest: stripBounds(rest) }
  return { point: null, rest }
}

const TYPE_WORDS = [
  '文本域', '输入框', '复选框', '滑动条', '进度条', '对话框', '可右滑', '可左滑', '可滚动', '可点击',
  '按钮', '文本', '列表', '图标', '图片', '开关', '选项', '标签', '菜单', '弹窗', '提示', '链接', '视频', '九宫格',
]

/** `文本 提示词设置` / `输入框 "xxx"` → { type, label } */
export function splitType(rest) {
  const m = /^([\u4e00-\u9fa5]{2,4})\s+(.+)$/.exec(rest)
  if (m && TYPE_WORDS.includes(m[1])) return { type: m[1], label: unquote(m[2]) }
  return { type: null, label: unquote(rest) }
}

function unquote(s) {
  const t = s.trim()
  if ((t.startsWith('"') && t.endsWith('"')) || (t.startsWith('“') && t.endsWith('”'))) return t.slice(1, -1)
  return t
}

/** 支持多种坐标写法：
 *   (x1,y1)-(x2,y2) / (x1, y1, x2, y2) / x1,y1-x2,y2 / 单点 (x,y)
 */
/** 从截图 base64 里读出像素尺寸（PNG IHDR / JPEG SOF），用来判断坐标空间 */
export function imagePixels(b64) {
  let buf
  try {
    buf = Buffer.from(b64, 'base64')
  } catch {
    return null
  }
  if (buf.length > 24 && buf[0] === 0x89 && buf[1] === 0x50) {
    return { w: buf.readUInt32BE(16), h: buf.readUInt32BE(20), format: 'png' }
  }
  if (buf.length > 4 && buf[0] === 0xff && buf[1] === 0xd8) {
    let i = 2
    while (i + 9 < buf.length) {
      if (buf[i] !== 0xff) {
        i++
        continue
      }
      const marker = buf[i + 1]
      const len = buf.readUInt16BE(i + 2)
      if (marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc) {
        return { w: buf.readUInt16BE(i + 7), h: buf.readUInt16BE(i + 5), format: 'jpeg' }
      }
      i += 2 + len
    }
  }
  return null
}

export function parseBounds(s) {
  if (!s) return null
  let m = /\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)\s*[-–~至]\s*\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)/.exec(s)
  if (m) return rect(+m[1], +m[2], +m[3], +m[4])
  m = /\(\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*\)/.exec(s)
  if (m) return rect(+m[1], +m[2], +m[3], +m[4])
  m = /(?:^|\s)(-?\d+)\s*,\s*(-?\d+)\s*[-–~]\s*(-?\d+)\s*,\s*(-?\d+)/.exec(s)
  if (m) return rect(+m[1], +m[2], +m[3], +m[4])
  m = /\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)/.exec(s)
  if (m) return rect(+m[1], +m[2], +m[1], +m[2])
  return null
}

function rect(x1, y1, x2, y2) {
  const r = { x1: Math.min(x1, x2), y1: Math.min(y1, y2), x2: Math.max(x1, x2), y2: Math.max(y1, y2) }
  r.cx = Math.round((r.x1 + r.x2) / 2)
  r.cy = Math.round((r.y1 + r.y2) / 2)
  r.w = r.x2 - r.x1
  r.h = r.y2 - r.y1
  return r
}

const BOUNDS_PATTERNS = [
  /\(\s*-?\d+\s*,\s*-?\d+\s*\)\s*[-–~至]\s*\(\s*-?\d+\s*,\s*-?\d+\s*\)/g,
  /\(\s*-?\d+\s*,\s*-?\d+\s*,\s*-?\d+\s*,\s*-?\d+\s*\)/g,
  /(?:^|\s)-?\d+\s*,\s*-?\d+\s*[-–~]\s*-?\d+\s*,\s*-?\d+/g,
  /\(\s*-?\d+\s*,\s*-?\d+\s*\)/g,
]

/** 从元素行里剥掉坐标片段，留下纯文本/描述 */
export function stripBounds(s) {
  let out = s
  for (const re of BOUNDS_PATTERNS) out = out.replace(re, ' ')
  return out.replace(/\s+/g, ' ').trim()
}

export function sha256(input) {
  const h = crypto.createHash('sha256')
  h.update(Buffer.isBuffer(input) ? input : String(input), Buffer.isBuffer(input) ? undefined : 'utf8')
  return h.digest('hex').slice(0, 16)
}

const DEFAULT_IGNORE = [
  /\b\d{1,2}:\d{2}(?::\d{2})?\b/g, // 时钟
  /\b\d{1,3}\s?%/g, // 电量
]

/** 树签名：去掉易变片段后按行哈希，避免时钟/电量把「没变化」算成变化 */
export function hashTree(lines, extraIgnore = []) {
  const ignores = [...DEFAULT_IGNORE, ...extraIgnore.filter(Boolean)]
  const normalized = lines
    .map((l) => {
      let s = l
      for (const re of ignores) s = s.replace(re, '')
      return s.replace(/\s+/g, ' ').trim()
    })
    .filter(Boolean)
    .join('\n')
  return sha256(normalized)
}

/** 元素匹配：text / desc 同一条元素行里都算（无障碍描述和文本通常在同一行） */
export function matchElements(screenData, { text, exact = false, regex = false, nth = 0 }) {
  const needle = String(text)
  let re = null
  if (regex) re = new RegExp(needle, 'i')
  const hits = []
  for (const el of screenData.elements) {
    const hay = el.hay || el.text
    const hit = re ? re.test(hay) : exact ? hay === needle : hay.toLowerCase().includes(needle.toLowerCase())
    if (hit) hits.push(el)
  }
  return { hits, picked: hits[nth] || null }
}

export function describeElement(el) {
  const b = el.bounds
  const t = el.type ? `${el.type} ${el.text}` : el.text
  return b ? `${t} @${b.cx},${b.cy}` : t
}
