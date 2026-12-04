// 离线验收：用假桥接把「命中 / 未命中 / 降级 / 元素缺失 / 屏幕不可用」逐条跑一遍。
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createFakeBridge } from './fake-bridge.mjs'
import { unifiedClick, summarize } from '../src/click.mjs'
import { parseScreen, parseBounds, matchElements } from '../src/screen.mjs'

const SOCK = '/tmp/uclick-test.sock'
let pass = 0
let fail = 0
const cases = []

async function withBridge(scenario, fn, extra = {}) {
  const fb = createFakeBridge({ scenario, ...extra })
  await fb.listen(SOCK)
  try {
    return await fn(fb)
  } finally {
    await fb.close()
  }
}

function test(name, fn) {
  cases.push({ name, fn })
}


const HERE = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(HERE, '..')

/** 起一个 uclick-adb（会调假 adb），返回 { port, stop, stateFile } */
async function startAdbBridge({ mode = 'ok', port = 17329 } = {}) {
  const stateFile = `/tmp/fake-adb-state-${Date.now()}-${Math.random().toString(16).slice(2)}.json`
  fs.writeFileSync(stateFile, JSON.stringify({ selected: null, mode }))
  const child = spawn(process.execPath, [path.join(ROOT, 'bin/adb-bridge.mjs'), '--port', String(port)], {
    env: { ...process.env, UCLICK_ADB: `${process.execPath} ${path.join(HERE, 'fake-adb.mjs')}`, FAKE_ADB_STATE: stateFile },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  await new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error('uclick-adb 没起来')), 5000)
    child.stdout.on('data', (d) => {
      if (String(d).includes('已监听')) {
        clearTimeout(t)
        resolve()
      }
    })
    child.on('exit', (c) => reject(new Error(`uclick-adb 退出 ${c}`)))
  })
  return {
    port,
    stateFile,
    state: () => JSON.parse(fs.readFileSync(stateFile, 'utf8')),
    stop: () => child.kill(),
  }
}

const OPTS = { bridge: `unix:${SOCK}`, timeoutMs: 600, pollMs: 60, settleMs: 20 }

test('元素寻址 + 无障碍点击：命中 changed=true', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt' })
    assert.equal(r.ok, true)
    assert.equal(r.changed, true)
    assert.equal(r.hit.injector, 'accessibility')
    assert.equal(r.attempts.length, 1)
    assert.ok(r.hit.elapsedMs >= 0)
    assert.ok(r.hit.elapsedMs < 700)
  })
})

test('命中目标是文件条目本身，不是旁边的「空白区」', async () => {
  await withBridge('ok', async (fb) => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt' })
    assert.equal(r.changed, true)
    assert.equal(fb.state.selected, '报告.txt')
  })
})

test('点不可点区域：false，不假成功', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, text: '空白区' })
    assert.equal(r.ok, true)
    assert.equal(r.changed, false)
    assert.equal(r.verdict, '未命中')
    assert.equal(r.attempts.length, 2) // 两种注入都试过
    assert.equal(r.hit, null)
  })
})

test('坐标点空白：false，不假成功', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, mode: 'coord', x: 500, y: 950 })
    assert.equal(r.changed, false)
    assert.equal(r.verdict, '未命中')
  })
})

test('坐标点文件条目：命中', async () => {
  await withBridge('ok', async (fb) => {
    const r = await unifiedClick({ ...OPTS, mode: 'coord', x: 500, y: 330 })
    assert.equal(r.changed, true)
    assert.equal(fb.state.selected, '报告.txt')
  })
})

test('注入器静默失效（返回成功但界面不动）：false', async () => {
  await withBridge('silent', async () => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt' })
    assert.equal(r.changed, false)
    assert.equal(r.verdict, '未命中')
    assert.ok(r.attempts.every((a) => a.ok === true)) // 注入都"成功"，但核验否掉
  })
})

test('无障碍无效时自动降级到 InputManager：命中，命中方式=input', async () => {
  await withBridge('acc-broken', async (fb) => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt' })
    assert.equal(r.changed, true)
    assert.equal(r.hit.injector, 'input')
    assert.equal(r.attempts.length, 2)
    assert.equal(r.attempts[0].changed, false)
    assert.equal(fb.state.selected, '报告.txt')
  })
})

test('指定 accessibility 也允许换 input 重试一次', async () => {
  await withBridge('acc-broken', async () => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt', inject: 'accessibility' })
    assert.equal(r.changed, true)
    assert.equal(r.hit.injector, 'input')
  })
})

test('指定 input：只用 InputManager 即命中', async () => {
  await withBridge('acc-broken', async () => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt', inject: 'input' })
    assert.equal(r.changed, true)
    assert.equal(r.attempts[0].injector, 'input')
    assert.equal(r.attempts[0].ok, true)
  })
})

test('元素不存在：ok=false 元素未找到，绝不返回成功', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, text: '不存在的条目' })
    assert.equal(r.ok, false)
    assert.equal(r.changed, null)
    assert.equal(r.verdict, '元素未找到')
    assert.equal(r.attempts.length, 0)
  })
})

test('屏幕读不到：ok=false 屏幕不可用', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt' })
    assert.equal(r.ok, false)
  }, { screenOn: false })
})

test('--verify image 也认变化（截图哈希）', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, text: '照片.jpg', verify: 'image' })
    assert.equal(r.changed, true)
    assert.equal(r.attempts[0].imageChanged, true)
  })
})

test('树解析与坐标解析', async () => {
  const res = {
    content: [
      { type: 'text', text: 's7\n[1] 返回 (0,0)-(100,100)\n[2][3] 报告.txt (110,300)-(900,360)\n' },
      { type: 'image', data: 'AAAA' },
    ],
  }
  const p = parseScreen(res)
  assert.equal(p.screen, 's7')
  assert.equal(p.elements.length, 2)
  assert.equal(p.elements[1].text, '报告.txt')
  assert.equal(p.elements[1].id, 2)
  assert.deepEqual([p.elements[1].bounds.cx, p.elements[1].bounds.cy], [505, 330])
  assert.ok(p.imageHash)
  assert.deepEqual(parseBounds('(10,20,30,40)'), { x1: 10, y1: 20, x2: 30, y2: 40, cx: 20, cy: 30, w: 20, h: 20 })
  const m = matchElements(p, { text: '报告' })
  assert.equal(m.hits.length, 1)
})

test('时钟变化不算界面变化', async () => {
  const a = parseScreen({ content: [{ type: 'text', text: 's1\n[1] 状态 09:41\n[2] 报告.txt' }] })
  const b = parseScreen({ content: [{ type: 'text', text: 's1\n[1] 状态 09:42\n[2] 报告.txt' }] })
  assert.equal(a.treeHash, b.treeHash)
})


test('坐标在设备像素空间：自动换算成截图像素，无障碍就能点', async () => {
  await withBridge('ok', async (fb) => {
    const r = await unifiedClick({ ...OPTS, mode: 'coord', x: 2300, y: 1050, verify: 'image' })
    assert.equal(r.changed, true)
    assert.equal(r.hit.injector, 'accessibility')
    assert.match(String(r.attempts[0].detail), /按编号点击/)
    assert.equal(fb.state.selected, '大屏文件.txt')
  })
})

test('推不出设备分辨率时：改按「坐标所在元素」的编号点击', async () => {
  await withBridge('ok', async (fb) => {
    // 不给 image，imageSize 为空 → 无法换算；但点落在元素内，还能按编号点
    const r = await unifiedClick({ ...OPTS, mode: 'coord', x: 500, y: 330 })
    assert.equal(r.changed, true)
    assert.equal(fb.state.selected, '报告.txt')
  })
})

test('两种注入都真的点不下去：注入不可用，不是未命中也不是成功', async () => {
  await withBridge('dead', async () => {
    const r = await unifiedClick({ ...OPTS, text: '列表' })
    assert.equal(r.ok, false)
    assert.equal(r.changed, null)
    assert.equal(r.verdict, '注入不可用')
    assert.equal(r.attempts.length, 2)
    assert.ok(r.notes.length > 0)
  })
})

test('坐标落空但换算可行：点下去没变化，如实报未命中', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, mode: 'coord', x: 2400, y: 200, verify: 'image' })
    assert.equal(r.ok, true)
    assert.equal(r.changed, false)
    assert.equal(r.verdict, '未命中')
  })
})

test('元素点不可点（无障碍已点但无变化）：false 且 ok=true', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, text: '已选择' })
    assert.equal(r.ok, true)
    assert.equal(r.changed, false)
    assert.equal(r.verdict, '未命中')
  })
})


test('只出现瞬时高亮（水波纹）：false，不算命中', async () => {
  await withBridge('ripple', async () => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt', timeoutMs: 1200, pollMs: 60, settleMs: 20, stabilityMs: 450 })
    assert.equal(r.changed, false)
    assert.equal(r.verdict, '未命中')
    assert.equal(r.attempts[0].transient, true)
    assert.match(r.notes.join(' '), /瞬时高亮/)
  })
})


test('屏幕号变化不算界面变化（真机每次读屏都会换号）', async () => {
  const a = parseScreen({ content: [{ type: 'text', text: '屏幕 s133 · 文件 · 横屏 · 共 17 项\n  [11] 文本 “下载”中的文件 @1342,639' }] })
  const b2 = parseScreen({ content: [{ type: 'text', text: '屏幕 s137 · 文件 · 横屏 · 共 17 项\n  [11] 文本 “下载”中的文件 @1342,639' }] })
  assert.equal(a.treeHash, b2.treeHash)
})


test('同一行并排多个元素要拆开（真机常见）', async () => {
  const p2 = parseScreen({
    content: [
      {
        type: 'text',
        text: '屏幕 s106 · 文件 · 横屏 · 共 17 项\n  [2] 文本 下载内容 @249,333   [3] 文本 DSH-Go @557,333   [4] 文本 出图 @812,333',
      },
    ],
  })
  assert.equal(p2.elements.length, 3)
  assert.deepEqual(p2.elements.map((e) => e.text), ['下载内容', 'DSH-Go', '出图'])
  assert.deepEqual(p2.elements.map((e) => e.id), [2, 3, 4])
  const m = matchElements(p2, { text: 'DSH-Go' })
  assert.equal(m.picked.id, 3)
  assert.deepEqual([m.picked.bounds.cx, m.picked.bounds.cy], [557, 333])
})

test('紧挨着的编号 [2][3] 仍是同一个元素', async () => {
  const p3 = parseScreen({ content: [{ type: 'text', text: '屏幕 s1 · x\n  [2][3] 文本 报告.txt @100,200' }] })
  assert.equal(p3.elements.length, 1)
  assert.deepEqual(p3.elements[0].ids, [2, 3])
  assert.equal(p3.elements[0].text, '报告.txt')
})


test('编号失效（目标不可用）：重读后重点，最终命中', async () => {
  await withBridge('stale', async (fb) => {
    const r = await unifiedClick({ ...OPTS, text: '报告.txt' })
    assert.equal(r.changed, true)
    assert.equal(r.hit.injector, 'accessibility')
    assert.equal(r.hit.retries, 1)
    assert.equal(fb.state.selected, '报告.txt')
  })
})


test('adb 后端：元素寻址命中（id → 坐标 → input tap）', async () => {
  const ab = await startAdbBridge({ mode: 'ok' })
  try {
    const r = await unifiedClick({ bridge: `tcp:127.0.0.1:${ab.port}`, text: '报告.txt', timeoutMs: 800, pollMs: 60, settleMs: 20 })
    assert.equal(r.changed, true)
    assert.equal(ab.state().selected, '报告.txt')
  } finally {
    ab.stop()
  }
})

test('adb 后端：input 不生效时如实报未命中', async () => {
  const ab = await startAdbBridge({ mode: 'noop' })
  try {
    const r = await unifiedClick({ bridge: `tcp:127.0.0.1:${ab.port}`, text: '报告.txt', timeoutMs: 600, pollMs: 60, settleMs: 20 })
    assert.equal(r.changed, false)
    assert.equal(r.verdict, '未命中')
  } finally {
    ab.stop()
  }
})

test('adb 后端：点不可点区域 false', async () => {
  const ab = await startAdbBridge({ mode: 'ok' })
  try {
    const r = await unifiedClick({ bridge: `tcp:127.0.0.1:${ab.port}`, text: '空白区', timeoutMs: 600, pollMs: 60, settleMs: 20 })
    assert.equal(r.changed, false)
  } finally {
    ab.stop()
  }
})


test('坐标落空时走精确坐标：换算后点空白不变，报未命中', async () => {
  await withBridge('ok', async () => {
    const r = await unifiedClick({ ...OPTS, mode: 'coord', x: 2600, y: 200, verify: 'image', exactPoint: true })
    assert.equal(r.ok, true)
    assert.equal(r.changed, false)
    assert.match(String(r.attempts[0].detail), /截图像素/)
  })
})

test('--device-size 指定分辨率后换算精确', async () => {
  await withBridge('ok', async (fb) => {
    const r = await unifiedClick({ ...OPTS, mode: 'coord', x: 2300, y: 1050, verify: 'image', exactPoint: true, deviceSize: { w: 2712, h: 1220 } })
    assert.equal(r.changed, true)
    assert.equal(fb.state.selected, '大屏文件.txt')
  })
})

for (const c of cases) {
  try {
    await c.fn()
    console.log(`✓ ${c.name}`)
    pass++
  } catch (e) {
    console.log(`✗ ${c.name}\n   ${e.message}`)
    fail++
  }
}

console.log(`\n${pass} 通过 / ${fail} 失败`)
process.exit(fail ? 1 : 0)
