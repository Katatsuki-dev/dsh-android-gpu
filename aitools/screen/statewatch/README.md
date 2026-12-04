# statewatch / sw —— 应用内状态读取

一句话：**盯着前台 App 里那行百分比，采样成序列，判「停滞」，再把这段停滞的 logcat 拉出来对齐**——不用干等，也不用假装看懂了。

作者：**林见** · MIT

> 林见，「见」取自「只认看见的，不认猜的」——这个工具的全部结论都建立在看得见的样本上。
> 谁都可以拿去用、改、再开源；署名留着就行。

## 为什么这么做

| 常见做法 | 问题 |
|---|---|
| 人盯着屏幕等 | 90 秒的「0%」和 3 秒的「0%」看起来一样，等到最后才知道失败 |
| 反复调 MCP `screen` | 要抢屏幕锁，和别的对话互相排队（本机实测会 30s 超时）|
| 只抓 logcat | App 完全不写日志时，日志里「没有下载失败」和「下载正常」长得一样 |
| 只看画面 | 进度卡住时界面往往还在转圈，看不出停没停 |

`sw` 走本机 **adb（shell 身份）**，只用两条只读通道：`uiautomator dump`（可见文本）和 `logcat --pid`（该进程日志）。
不申请 DSH 手机操控锁、不点屏幕、不改设置，所以**和别的对话并行跑不会互相抢权限**。

## 命令

```bash
sw start --pkg io.github.xororz.localdream --interval 3 --duration 600
sw status            # 样本数、是否还在采
sw report --stall 90 # 进度曲线 + 停滞点 + 日志片段 + 结论
sw stop              # 提前结束
sw demo              # 验收夹具：0% 停滞 90s + 日志空 → 下载失败
sw selftest          # 14 项单测，不碰手机
```

退出码：`0` 正常 · `2` adb 不通 · `3` 无有效样本 · `4` 失败 · `5` 自检不一致 · `7` 检测到停滞（`--strict`）

## 一个真实报告长什么样

```
=== statewatch 报告 ===
包名   io.github.xororz.localdream
采样   31/31 有效 · 跨度 90s · 间隔 3s
进程   pid 9418 · logcat 0 行 · 停滞阈值 90s
字段   值%  ·  自动选中 label='{v}%'（覆盖 31/31，1 种取值）
序列   0% → 0% · 31 点 · 1 种取值
曲线   ▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁▁

   0 ┤●●●●●●●●●●●●●●●●●●●●●●●●●●●●●●●
     └───────────────────────────────
      0s                           90s

--- 停滞点（≥90s） ---
[1] 0% 保持 90s（+0s → +90s，样本 #0–#30）
    logcat: （该时间窗内 0 行 —— 进程静默）

⛔ 结论: 0% 停滞 90 秒，logcat 无输出，判定为下载失败
```

结论只有几种，都带数字，不给模糊话：

- `X% 停滞 N 秒，logcat 无输出，判定为下载失败`（X=0）
- `X% 停滞 N 秒，logcat 无输出，判定为下载中断（无重试、无报错，进程静默）`
- `X% 停滞 N 秒，logcat M 行（含 K 行 E/F 报错），判定为下载失败`
- `进度 A% → B%，没有超过阈值的停滞，仍在推进` / `…判定为已完成`
- `界面 N 秒无任何变化，判定为卡住/无响应`（抽不到百分比时的文本模式）
- `采样期间目标 App 一次都没在前台（前台是 X），本次没有可判定的进度`

## 实现要点

1. **采样在手机上跑，不占连接**
   `sw start` 把 `statewatch_sampler.sh` 推到 `/data/local/tmp`，用 `nohup ... &` 脱离 adb，
   目录 `/data/local/tmp/statewatch/<run>/`：`index.txt`（每轮 `i|ts|pid|focus|ok|bytes`）、
   `NNN.xml`（UI 树快照）、`logcat.txt`（`logcat -d -v epoch --pid=N -t 200` 逐轮追加）、`meta.txt`。
   一轮 `uiautomator dump` 约 2.5s，所以实际采样间隔 ≈ `max(--interval, 2.5s)`。

2. **字段自动挑选**
   从所有 `text` / `content-desc` 里抽 `NN%`、`a/b`、`512 MB / 1.2 GB` 三类数值，
   按「覆盖率 → 百分比优先 → 标签含下载/进度 → 有变化 → 单调性」打分选一条；
   全都不动就换下一个候选。要指定：`--field '已下载'`。

3. **停滞判定**
   同样的值连续保持 ≥ `--stall` 秒即为一个停滞点；相邻样本间隔 > 15s（采样断了）就断开，
   不会把两段不同值的静默缝成一个。日志窗取 `[t0-1.5s, t1+1.5s]`，逐行带相对时间打印。

4. **前台过滤（重要）**
   每个样本都记了 `mCurrentFocus`。目标包名不在前台（切走了、锁屏了、别的对话在用手机）
   的样本**直接剔除**并报数，绝不把别人的界面当成目标的进度。

5. **不写日志≠失败**
   App 静默时结论明确写「logcat 无输出」，同时把停滞前最后 3 行也带上——判断依据摆出来，不靠猜。

## 已知坑

- `uiautomator dump` 会短暂建立 UiAutomation 连接，和其他无障碍注入（`tyin`、`uclick`）**同一瞬间**打架；
  要并行做点击类操作时把 `--interval` 放大或先 `sw stop`。
- HyperOS 熄屏/锁屏时 `mCurrentFocus` 为 `null`，这些样本按「不在前台」剔除。
- 纯 WebView / 自绘（SurfaceView/OpenGL）界面 `dump` 可能拿不到文本；此时用 `--reader dumpsys`
  抓 `dumpsys activity top`，或给 `--field` 指定正则。
- 采样器是后台进程，App 被杀、`pidof` 为空时 logcat 段自动跳过，不会中断采样。
- adb 端口默认 `127.0.0.1:6677`（`ADB=...` 可覆盖），本机 shell 身份，无 root / 无 Shizuku。
- 不需要新端口：本工具没有常驻服务，一次性 adb 命令即可（端口表不登记）。

## 目录

```
/root/aitools/screen/statewatch/
├── sw                      # CLI（软链到 /root/aitools/bin/sw、/usr/local/bin/sw）
├── statewatch_sampler.sh   # 设备端采样器（推送到 /data/local/tmp）
├── analyze.py              # 分析/渲染（文本报告 · dsh-ui JSON · 停滞判定）
├── README.md
└── tests/{make_fixture.py, run_tests.py}
```

## 许可

MIT · © 林见
