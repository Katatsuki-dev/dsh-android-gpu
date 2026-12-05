# 假活进程：任务在跑、端口却不通

> 2026-12-05 踩到的坑。排障时最容易误判的一类：**进程存在，但它不干活。**

## 现象

一个用 supervisor 托管的本地 HTTP 服务，出图/看图用。

```bash
taskd list
# t1205201705b8ff  shell  running   …  bash /root/bin-gallery-serve.sh
ps aux | grep '[h]ttp.server'
# 9904 python3 -m http.server 8901 --bind 0.0.0.0     ← 进程明明在
```

但：

```bash
curl -s -m 4 http://127.0.0.1:8901/
# curl: (7) Failed to connect        ← 或者 (52) Empty reply
```

托管显示 `running`，`ps` 显示进程在，`curl` 连不上。
**三个信息互相矛盾，于是很容易得出"是网络问题"的错判。**

## 真因：进程被 SIGSTOP 了

托管器在内存吃紧时会 `SIGSTOP` 非 critical 任务（暂停，不杀）。
被暂停的进程：

- 仍然出现在 `ps` 里，`state` 是 `T`（stopped）
- **不再 listen**，端口也不响应
- 托管器那边状态仍是 `running`，因为它没死

```bash
ps -o pid,stat,cmd -p <PID>
#  9904 T   python3 -m http.server 8901 …
#       ↑ T = stopped by job control signal
```

另一个同症状的来源：旧进程还占着端口，新的在 `bind: Address already in use`
里循环重试。两种都表现为"进程在、端口死"。

## 怎么判

```bash
# 1. 看状态位，T 就是被暂停
ps -o pid,stat,cmd -p $(pgrep -f 'http.server 8901')

# 2. 看端口有没有人 listen（root 下 /proc/net/tcp 也可读）
ss -ltnp 2>/dev/null | grep 8901

# 3. 分清"拒绝"和"空回复"
curl -s -o /dev/null -w '%{http_code}\n' -m 4 http://127.0.0.1:8901/
#   000/exit 7  = 没人 listen
#   000/exit 52 = 有人听但立刻断开（半死）
```

## 怎么修

```bash
# 按 pid 精确杀，别用 pkill -f（那条命令行里就含这个字符串，会打到自己）
for p in $(pgrep -f 'http.server 8901'); do kill -9 "$p"; done
taskd cancel <旧任务id>
taskd submit --kind shell --critical --cmd "bash /root/bin-gallery-serve.sh"
```

`--critical` 让它在内存降级时**不被暂停** —— 常驻服务都应该加。

## 顺带两条

1. **托管器报 `running` 不等于服务可用。** 判定标准永远是"能不能拿到正确响应"，不是进程表。
2. **服务脚本要带自愈循环**，并且把端口占用当成常态处理：

```bash
while :; do python3 -m http.server 8901 --bind 0.0.0.0 || true; sleep 1; done
```

3. 局域网 IP 会变（换热点、重连）。给别人地址前**先 `hostname -I` 重新取一次**，
   别用昨天那个。
