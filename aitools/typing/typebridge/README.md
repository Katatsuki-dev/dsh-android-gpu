# TypeBridge — 给 AI 用的输入法

## 装（一次性）
1. 安装 `TypeBridge-1.0.apk`（无需联网、无第三方依赖）
2. 打开 App → 「1. 启用输入法」→ 列表里勾上 TypeBridge
3. 回到 App → 「2. 选择 TypeBridge 为当前输入法」

## 用（AI 侧）
```
ty "你好，世界"
ty --enter "收到"        # 回车
ty --send  "在吗"        # 触发聊天框发送
ty --del 3
ty --status
ty -f note.txt
```

通道：`127.0.0.1:17300`，行协议，AUTH 令牌校验，端口与令牌由输入法写到
`/sdcard/Android/data/com.local.typebridge/files/tb.runtime`，ty 自动读取并缓存到
`/root/aitools/typing/typebridge/state.json`。

## 密码框
`TYPE_TEXT_VARIATION_PASSWORD` 等字段自动锁定，AI 写入回 `LOCKED` 并被丢弃；
需要 AI 代输时点状态条右侧「放行」，只放行一次。

## 协议
```
AUTH <token>            -> OK <port>
TYPE <base64-utf8>      -> OK | LOCKED | ERR
TYPE_SOFT <base64>      -> 长文组合输入
ENTER / SEND            -> OK
DEL <n>                 -> OK
STATUS                  -> OK open|locked port=.. conns=..
PING / BYE
```
