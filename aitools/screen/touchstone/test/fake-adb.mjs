#!/usr/bin/env node
// 假 adb：给 bin/adb-bridge.mjs 做离线测试用。
// 用法：UCLICK_ADB="node test/fake-adb.mjs" node bin/adb-bridge.mjs ...
// 支持：shell uiautomator dump … / shell cat … / shell input tap X Y
import fs from 'node:fs'

const STATE = process.env.FAKE_ADB_STATE || '/tmp/fake-adb-state.json'
const dumpPath = '/tmp/fake-adb-dump.xml'

const FILES = [
  { label: '报告.txt', x1: 110, y1: 300, x2: 900, y2: 360 },
  { label: '照片.jpg', x1: 110, y1: 380, x2: 900, y2: 440 },
  { label: '空白区', x1: 110, y1: 900, x2: 900, y2: 980, inert: true },
]

function load() {
  try {
    return JSON.parse(fs.readFileSync(STATE, 'utf8'))
  } catch {
    return { selected: null, mode: 'ok' }
  }
}
function save(s) {
  fs.writeFileSync(STATE, JSON.stringify(s))
}

function xml(state) {
  const nodes = FILES.map((f) => {
    const mark = state.selected === f.label ? ' 已选中' : ''
    return `  <node index="0" text="${f.label}${mark}" resource-id="" class="android.widget.TextView" clickable="true" enabled="true" bounds="[${f.x1},${f.y1}][${f.x2},${f.y2}]" />`
  }).join('\n')
  return `<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>\n<hierarchy rotation="0">\n${nodes}\n</hierarchy>\n`
}

const argv = process.argv.slice(2)
while (argv[0] === '-s') argv.splice(0, 2)
if (argv[0] !== 'shell') process.exit(1)
const cmd = argv.slice(1).join(' ')

if (/^uiautomator dump/.test(cmd)) {
  fs.writeFileSync(dumpPath, xml(load()))
  process.stdout.write('UI hierarchy dumped to: /sdcard/_uclick_dump.xml\n')
  process.exit(0)
}
if (/^cat\s+\/sdcard\/_uclick_dump\.xml/.test(cmd)) {
  process.stdout.write(fs.existsSync(dumpPath) ? fs.readFileSync(dumpPath, 'utf8') : '')
  process.exit(0)
}
const tap = /^input tap (\d+) (\d+)/.exec(cmd)
if (tap) {
  const [x, y] = [+tap[1], +tap[2]]
  const state = load()
  if (state.mode !== 'noop') {
    const hit = FILES.find((f) => x >= f.x1 && x <= f.x2 && y >= f.y1 && y <= f.y2 && !f.inert)
    if (hit) state.selected = hit.label
  }
  save(state)
  process.stdout.write('')
  process.exit(0)
}
process.stderr.write(`fake-adb 不支持的命令：${cmd}\n`)
process.exit(1)
