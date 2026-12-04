#!/usr/bin/env node
// 统一点击 CLI。
import { unifiedClick, summarize } from '../src/click.mjs'

function parseArgs(argv) {
  const out = { _: [] }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '-h') {
      out.help = true
      continue
    }
    if (!a.startsWith('--')) {
      out._.push(a)
      continue
    }
    const key = a.slice(2)
    if (key === 'json' || key === 'exact' || key === 'regex' || key === 'dry-run' || key === 'help') {
      out[key] = true
      continue
    }
    const val = argv[++i]
    if (val === undefined) throw new Error(`参数 --${key} 缺少值`)
    out[key] = val
  }
  return out
}

const HELP = `Touchstone 试金石 · uclick

寻址：
  --text <文本>        按元素文本/无障碍描述包含匹配
  --desc <文本>        同 --text（描述与文本常在同一行）
  --exact              完全相等
  --regex              按正则匹配
  --nth <n>            取第 n 个匹配（0 起，默认 0）
  --x <px> --y <px>    按坐标

注入：
  --inject auto|accessibility|input   默认 auto（先无障碍，失败换 InputManager）

坐标模式：
  点落在某个元素里 → 默认按该元素编号点击（不需要 Shizuku）
  --exact-point        强制走精确坐标（按设备像素换算成截图像素后 tap_xy）
  --coord-space device|shot   坐标给的是设备像素（默认）还是截图像素
  --device-size 1220x2712     显式指定设备分辨率，换算更准

核验：
  --verify tree|image|both           默认 tree（UI 树签名；image 比截图哈希）
  --timeout <ms>       点击后等界面变化的窗口，默认 2500
  --poll <ms>          轮询间隔，默认 200
  --settle <ms>        点击后先等多久再开始比，默认 150
  --stability <ms>     变化要稳定多久才算数（滤掉水波纹），默认 450

其它：
  --bridge <spec>      unix:PATH / tcp:HOST:PORT / 省略=读手机桥接配置
  --json               输出完整 JSON
  --dry-run            只解析目标，不点
  -h, --help
`

const args = parseArgs(process.argv.slice(2))
if (args.help || args.h || args._[0] === 'help' || (!args.text && !args.desc && args.any == null && args.x == null)) {
  process.stdout.write(HELP)
  process.exit(args.help || args.h ? 0 : 2)
}

const raw = {
  mode: args.x != null && args.y != null ? 'coord' : 'element',
  text: args.text ?? args.desc ?? args.any,
  exact: !!args.exact,
  regex: !!args.regex,
  nth: args.nth != null ? Number(args.nth) : 0,
  x: args.x,
  y: args.y,
  inject: args.inject,
  verify: args.verify,
  timeoutMs: args.timeout != null ? Number(args.timeout) : undefined,
  pollMs: args.poll != null ? Number(args.poll) : undefined,
  settleMs: args.settle != null ? Number(args.settle) : undefined,
  stabilityMs: args.stability != null ? Number(args.stability) : undefined,
  bridge: args.bridge,
  exactPoint: !!args['exact-point'],
  coordSpace: args['coord-space'],
  deviceSize: args['device-size'],
}

try {
  if (args['dry-run']) {
    const { PhoneBridge } = await import('../src/bridge.mjs')
    const { readScreen } = await import('../src/click.mjs')
    const { matchElements, describeElement } = await import('../src/screen.mjs')
    const b = await PhoneBridge.connect(raw.bridge)
    await b.initialize()
    const s = await readScreen(b, { image: false })
    const { hits } = matchElements(s, { text: raw.text, exact: raw.exact, regex: raw.regex })
    b.close()
    if (args.json) {
      process.stdout.write(JSON.stringify({ screen: s.screen, elements: s.elements.length, treeHash: s.treeHash, hits: hits.map(describeElement) }, null, 2) + '\n')
    } else {
      process.stdout.write(`屏幕 ${s.screen || '?'} · ${s.elements.length} 个元素 · 命中 ${hits.length} 个\n`)
      for (const h of hits.slice(0, 20)) process.stdout.write(`  ${describeElement(h)}\n`)
    }
    process.exit(hits.length ? 0 : 1)
  }

  const result = await unifiedClick(raw)
  if (args.json) {
    process.stdout.write(JSON.stringify(result, null, 2) + '\n')
  } else {
    process.stdout.write(summarize(result) + '\n')
    if (result.target?.matched) process.stdout.write(`目标：${result.target.matched}\n`)
    for (const a of result.attempts) {
      const bits = [`${a.injector}`, a.ok ? '已注入' : `注入失败(${a.error})`, `变化=${a.changed}`, `${a.elapsedMs}ms`]
      process.stdout.write(`  · ${bits.join(' · ')}\n`)
    }
  }
  process.exit(result.changed === true ? 0 : result.ok === false ? 2 : 1)
} catch (e) {
  process.stderr.write(`uclick: ${e.message}\n`)
  process.exit(3)
}
