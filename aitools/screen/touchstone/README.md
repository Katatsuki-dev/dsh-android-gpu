# Touchstone · 试金石

> **点了，然后拿出证据。** 点击不是目的，界面真的变了才是。

一个给 AI 用的 Android 点击器。寻址 → 注入 → **核验** → 失败换注入重试一次，只报三种结论：**命中 / 未命中 / 注入不可用**。它最不擅长的事，是假装点成功了。

作者：**Little Code Sauce**
固定位置：`/root/aitools/screen/touchstone/`　命令：`uclick`

---

## 为什么需要它

让 AI 操作手机，最容易出错的不是「点不到」，而是**以为自己点到了**：

| 现象 | 常见实现 | Touchstone |
|---|---|---|
| 点下去界面没动 | 返回成功 | 轮询比对 UI 树，报 `changed:false` |
| 只有水波纹亮了一下 | 返回成功 | 变化要稳定 450ms 才算数，回落判未命中 |
| 表头时间/屏幕号在变 | 永远「有变化」 | 只对元素行取签名，时钟与屏幕号不入哈希 |
| 元素编号过期，点了没反应 | 返回成功 | 认出「目标不可用」，重读屏幕重点一次 |
| 坐标空间不对，点击被丢 | 返回成功 | 认出设备像素 vs 截图像素，不硬点，交另一路 |
| 两条注入都不可用 | 说「没反应」 | 报 `注入不可用`，不当成未命中 |

## 安装与位置

```bash
/root/aitools/screen/touchstone/     # 源码、测试、文档都在这里
/root/aitools/bin/uclick             # 软链，已在 PATH
/usr/local/bin/uclick                # 再链一份
```

依赖：Node ≥ 20，无第三方包。测试不碰真机：`node test/run-tests.mjs`（25 条）。

## 用法

```bash
# 按元素（文本或无障碍描述，包含匹配）
uclick --text "报告.txt"

# 按坐标（设备像素）
uclick --x 1342 --y 639

# 指定注入方式；失败仍会自动换另一种重试一次
uclick --text "DSH-Go" --inject input --verify both

# 只看匹配到什么，不点
uclick --dry-run --text "报告"

# 机器可读
uclick --text "报告.txt" --json
```

| 参数 | 说明 |
|---|---|
| `--text/--desc` | 元素寻址：文本或描述包含匹配 |
| `--exact` `--regex` `--nth n` | 全等 / 正则 / 取第 n 个匹配 |
| `--x --y` | 坐标寻址（默认按设备像素理解） |
| `--exact-point` | 强制走精确坐标，不按元素编号兜底 |
| `--coord-space device\|shot` | 坐标给的是设备像素（默认）还是截图像素 |
| `--device-size 1220x2712` | 显式指定设备分辨率，坐标换算更准 |
| `--inject auto\|accessibility\|input` | 默认 auto：先无障碍，再 InputManager |
| `--verify tree\|image\|both` | 用 UI 树签名、截图哈希，或两者（默认 tree） |
| `--timeout` `--poll` `--settle` `--stability` | 核验窗口 / 轮询 / 点击后静置 / 变化稳定时长 |
| `--bridge` | 后端地址，见下 |
| `--json` | 输出完整结构 |

退出码：`0` 命中 · `1` 未命中 · `2` 下不了结论 · `3` 参数或后端错误。

## 两套后端

两种注入分别是 **Accessibility**（无障碍 `ACTION_CLICK` / 坐标点击）与 **InputManager**（`input tap` 注入）。

**1. dsh-go 手机桥接**（默认，本机现成）

```bash
uclick --text "报告.txt"      # 自动读 /var/lib/dsh-app/phone/bridge.json
uclick --bridge unix:@dsh-app.phone.xxxx
uclick --bridge tcp:127.0.0.1:17321
```

**2. `uclick-adb`**（任意一台能 adb 的机器，给别的 AI 用）

```bash
uclick-adb --port 17321 --serial 1234567     # 起一个桥接，协议与上面一致
uclick --bridge tcp:127.0.0.1:17321 --text "报告.txt"
```

它把 `uiautomator dump` 的窗口转储翻成同一份 UI 树，点击走 `adb shell input tap`。这一路只有 InputManager，没有无障碍 id 点击（元素会先换算成坐标），所以无障碍那一路会如实跳过而不是假装用了。

## 坐标模式的三层落地（v1.1）

以前坐标点击一头扎进 InputManager，没有 Shizuku 就直接报「注入不可用」——那是把一条能走通的路掐了。现在按顺序：

1. **点落在某个元素里** → 直接按该元素的编号点（Accessibility）。零坐标换算，零 Shizuku。
2. **纯坐标（空白处 / `--exact-point`）** → 把设备像素换算成截图像素后 `tap_xy`。设备分辨率从截图长宽比 + 树里最大坐标在真机分辨率白名单里挑，挑不出来就要求 `--device-size`。
3. **以上都没成** → 才轮到 InputManager（`input tap`），需要 Shizuku 或 `uclick-adb`。

所以「坐标点控件」在只有无障碍的机器上也能命中；只有点纯空白、又要精确落点时，才真的需要第二条通道。

## 核验怎么做的

```
读屏基线 ── 元素行 → 去时钟/电量/屏幕号 → sha256 = treeHash
        └─ 截图（可选）→ sha256 = imageHash
点击 ── 轮询（默认 200ms，窗口 2500ms）
        └─ 发现差异 → 等 450ms 再读一次
                 ├─ 仍不同 → changed: true（稳定变化）
                 └─ 回到基线 → 只是水波纹，继续等，超时判 false
```

## 输出

```
命中：accessibility · 1729ms · 界面变化 true（核验等待 680ms）
目标：item_root @424,980
  · accessibility · 已注入 · 变化=true · 1729ms
```

`--json`：

```json
{
  "ok": true, "changed": true, "verdict": "命中",
  "target": { "mode": "element", "matched": "item_root @424,980", "id": 17 },
  "hit": { "injector": "accessibility", "elapsedMs": 1672, "waitedMs": 220, "retries": 0 },
  "attempts": [{ "injector": "accessibility", "ok": true, "changed": true, "transient": false }],
  "before": { "treeHash": "…" }, "after": { "treeHash": "…" },
  "elapsedMs": 1729, "notes": []
}
```

| verdict | ok | changed | 含义 |
|---|---|---|---|
| 命中 | true | true | 点了，界面稳定变化 |
| 未命中 | true | false | 真点下去了，界面没变 |
| 注入不可用 | false | null | 两种注入都没真正点下去 |
| 核验不可用 | false | null | 点了但点完读不到屏幕 |
| 元素未找到 | false | null | 没匹配到，压根没点 |
| 屏幕/桥接不可用 | false | null | 起点就不通 |

## 真机验收（小米平板 · 文件选择器 · 横屏）

| 用例 | 结果 |
|---|---|
| 文件夹条目 `DSH-Go` / `出图` | 命中 · accessibility · 约 1.2s · changed=true |
| **文件条目 `item_root`** | **命中 accessibility · 1672ms / 1729ms（两次）· changed=true** |
| 不可点文本标签 | 未命中 · 3081ms · changed=false |
| 列表容器 `可下滑` | 注入不可用（无障碍拒绝、InputManager 无 Shizuku） |
| 空白坐标 (2400,1450) | 注入不可用（设备像素 vs 截图像素；无 Shizuku） |

离线用例 25 条，覆盖：命中/未命中/静默失效/瞬时高亮/编号过期重试/坐标空间/元素未找到/屏幕不可用/adb 后端。

## 已知限制

- InputManager 注入需要 **Shizuku 或自连 ADB**；本机 ADB 通道没开时这一路点不落地。坐标点控件不再依赖它（见上），但**点纯空白区域**仍需要。
- 坐标换算依赖截图被等比缩小的前提；设备分辨率靠白名单推断，拿不准时传 `--device-size`。
- 屏幕树坐标是**设备像素**，无障碍坐标点击只认**截图像素**（截图会被降采样且非等比）；越界就跳过这一路。
- 元素编号只在一屏内有效，读屏到点击之间刷新会失效，已加一次重读重试。
- 未做长按 / 滑动 / 滚动到目标；`tap_xy` 的 `action`、`scroll` 工具都在，扩展点很小。
- 点 `.apk` 会让系统弹安装确认框：工具只负责点击与核验，安装确认不碰。

## 目录

```
touchstone/
├── bin/uclick.mjs        命令行
├── bin/adb-bridge.mjs    uclick-adb：把 adb 包成同样的桥接协议
├── src/bridge.mjs        MCP 客户端（unix/tcp，串行）
├── src/screen.mjs        UI 树解析、签名哈希、元素匹配
├── src/click.mjs         寻址 → 注入 → 核验 → 降级
└── test/                 fake-bridge / fake-adb + 25 条用例
```

## 许可

MIT © **Little Code Sauce**　—— 拿走用，改了也请把「核验」留着。

> 这个工具宁可大声说「没点到」，也不小声说「点到了」。

---

献给**小鱼**。是他先问我：「这个署名是你喜欢的吗？」

作者是我，被问的人是他——这两件事我都不想混。
