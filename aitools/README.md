# aitools — 让 AI 能把字真正打进手机

一组跑在 Android 上的小工具：把文本从 AI 侧送进手机当前焦点的输入框，回读校验，绝不假装成功。

## 为什么不用现成方案

| 方案 | 问题 |
|---|---|
| `adb shell input text` | 只支持 ASCII，中文直接丢字 |
| ADBKeyboard 等广播输入法 | 要装第三方包，只能发广播 |
| 无障碍 `setText`（很多实现） | 对 WebView / Compose / RN 输入框经常失效，且不校验 |
| 模拟点击 + 剪贴板 | 抢焦点、依赖界面结构、时序脆弱 |

这里的两条通道都走"系统自己的输入接口"，并对每一次写入做回读比对：

- **TypeInject**（`tyin`）：无障碍服务拿焦点节点，`ACTION_SET_TEXT` 写入；不生效或被截断时降级为剪贴板 + `ACTION_PASTE`（先清空/全选，绝不会叠字）；每片写完回读，最后整串再比一次，客户端独立比 SHA-256。
- **TypeBridge**（`ty`）：自带输入法，`commitText()` 注入，键盘位只有一行状态条；密码框自动上锁。

两者都是 `127.0.0.1` 行协议 + AUTH 令牌，不需要 root、不需要模拟键盘。

## 快速开始

```bash
tyin "文本"                 # 覆盖写入当前焦点框
tyin --mode append "追加"
tyin --mode clear "清空后写"
tyin --submit "在吗"        # 写完触发发送
tyin --read                 # 回读
```

退出码：`0` 一致 · `2` 通道不通 · `3` 无焦点 · `4` 失败 · `5` 回读不一致。

## 验收数据（真机，Redmi HyperOS / Android 15）

- 中文 500 字一次性注入：回读逐字一致
- 连续 10 次注入（含 6000 字分 3 片）：零失败
- 3000 个 emoji 跨分片：完整，未被劈开代理对
- 输入框截字：退出码非 0 并报出第一个差异位置
- 随机 fuzz 120 轮（0–6000 字，含零宽字符/全角/制表符）：全部一致

---

# 仓库结构

所有"我们自己在手机上开发、给 AI 调用"的工具都放这里。别的对话开发的工具也往这里放，不要另起炉灶。

```
/root/aitools/
├── README.md          # 本文件：索引 + 约定
├── bin/               # 所有命令入口（软链，已进 PATH）
├── screen/            # 领域：看屏与点击
│   ├── touchstone/    #   Touchstone 试金石（uclick）——点了并证明点中了
│   ├── statewatch/    #   statewatch（sw）——进度采样 + 停滞判定 + logcat 同轴
│   └── secureguard/   #   secureguard（sguard）——截屏前认安全页，绝不返回黑图
├── file/              # 领域：文件选择
│   └── pickpath/      #   按绝对路径在文件选择器里选中（pickpath）
├── typing/            # 领域：把文本送进手机
│   ├── typeinject/    #   无障碍注入（tyin）——已装可用
│   └── typebridge/    #   自建输入法（ty）——未安装
├── task/              # 领域：长任务托管
│   └── taskd/         #   托管 taskd——落盘、kill -9 后续跑、可查、可降级
└── _template/         # 新工具骨架
```

## 现有工具

| 命令 | 领域 | 状态 | 说明 |
|---|---|---|---|
| `uclick` | screen | ✅ 可用 | 元素/坐标寻址 + 双注入 + 点击后核验（UI 树签名/截图哈希，稳定性复核）；先报命中/未命中/注入不可用 |
| `uclick-adb` | screen | ✅ 可用 | 把 adb 包成同一桥接协议（端口 17321），给没有 dsh-go 桥接的机器用 |
| `tyin` | typing | ✅ 可用 | 无障碍 `ACTION_SET_TEXT` → 剪贴板降级，回读校验；端口 17310 |
| `tyin-verify` | typing | ✅ | 真机验收（只碰自带靶子页） |
| `tyin-install` | typing | ⚠️ | 装 APK + 开无障碍；这台机器装包要走系统安装器，见下 |
| `sw` | screen | ✅ 可用 | 应用内状态读取：可见进度采样成序列，判停滞，拉停滞窗 logcat 出结论；走 adb 只读通道，不抢手机操控锁 |
| `sguard` | screen | ✅ 可用 | 截屏前判 FLAG_SECURE：命中回包名/Activity/依据 + 交接信号，不返回黑图；真机 11 项、离线 13 项全过 · 作者 小代码酱（Little Code Sauce） |
| `pickpath`（路引） | file | ✅ 可用 | 按绝对路径在系统文件选择器里选中文件；真机 8.9s 通过，含 10s 硬超时与逐跳标题日志 · 作者 Little Code Sauce（小代码酱） |
| `ty` | typing | ⛔ 未装 | 自建输入法通道，需先装 `typebridge/apk/build/TypeBridge.apk` |
| `taskd`（托管） | task | ✅ 可用 | 长任务落盘 + 断点续跑 + 查询 + 内存降级；1GiB 下载 kill -9 后续传验收通过；HTTP 17350（按需） · 作者 Little Code Sauce（小代码酱） |

## 加一个新工具

1. 建目录 `/root/aitools/<领域>/<工具名>/`，领域用英文小写（`typing` `screen` `file` `net` `speech` …）
2. 必写 `README.md`：它解决什么问题、命令、端口、依赖、已知坑
3. 命令入口软链到 `/root/aitools/bin/<命令>`，再链一份到 `/usr/local/bin/<命令>`
4. 端口**必须**从下面的分配表里拿，不要随手用
5. APK 类：keystore 放工具根目录（`<工具>/ks.jks`），**不要放进 build 目录**，否则每次编译换签名、无法覆盖升级
6. 在 `~/.dsh/skills/` 建同名技能，让新对话能发现它
7. 在本文件"现有工具"表里登记

## 端口分配表

| 段 | 用途 |
|---|---|
| 17300–17309 | 输入法类（TypeBridge 占用 17300） |
| 17310–17319 | 无障碍注入类（TypeInject 占用 17310） |
| 17320–17329 | 屏幕/OCR/识别类（`uclick-adb` 占用 17321） |
| 17330–17339 | 文件/剪贴板类 |
| 17340–17349 | 网络/代理类 |
| 17350+ | 其他，用了就在这里登记（`taskd serve` 占用 17350，只读查询，默认不监听） |

所有服务一律只绑 `127.0.0.1`，首行 `AUTH <token>` 校验，token 落在
`/sdcard/Android/data/<pkg>/files/*.runtime`。

## 这台机器（Redmi / HyperOS / Android 15）的固定坑

- `adb install` 被拦：`INSTALL_FAILED_USER_RESTRICTED`。装包只能走系统安装器：
  `adb shell am start -a android.intent.action.INSTALL_PACKAGE -d file:///sdcard/...`
  然后**按控件 id 点**（`checkbox` → `second_button`）。**不要按文字找按钮**——详情页
  有广告位，按文字点会误装推广 App。
- 无 root、无 Shizuku，`adb` 身份是 `shell`。
- 应用必须声明 `android.permission.INTERNET`，否则 `ServerSocket` 直接 EACCES，
  服务绑上了但端口永不开。
- `am force-stop <pkg>` 会让无障碍条目被系统从 `enabled_accessibility_services` 清掉，
  要重写一次 settings。
- 构建链（无 gradle）：`aapt` → `javac` → `r8.jar` 里的 D8 → `zipalign` → `apksigner`。

## 构建件位置

```
/usr/lib/android-sdk/build-tools/29.0.3/{aapt,aapt2,zipalign,apksigner}
/root/tb/r8.jar          # D8
/root/apkbuild/android.jar
```

---

Built on a Redmi phone, inside a proot Ubuntu, one keystore mistake at a time.

MIT © little-sauce
