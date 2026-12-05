# 本机常驻服务与自愈

> 引擎（DSH 的 node 进程）一重启，**proot 里所有后台进程一起消失**。
> 已确诊死因：`dumpsys activity exit-info` 显示 `reason=3 (LOW_MEMORY)`。
> 所以这里不是"让服务不崩"，而是"崩了以后怎么最快回来"。

## 一、四样东西

| 服务 | 作用 | 端口/文件 |
|---|---|---|
| 图集 HTTP | 把五个图片目录合成一个网页，手机浏览器看 | `8903`（原 8901 被未知进程占用，见下） |
| 索引重建 | 有新图就重建页面，按日期分组 + 搜索框 | `/root/workspace/图集服务/index.html` |
| 杀进程监听 | 实时抓 `kgsl/lmkd/powerkeeper/killinfo` 到文件 | `/root/work/logs/killwatch.log` |
| 内存采样 | 每分钟一行 `avail/free`，低于 1.5 GB 标 WARN | `/root/work/logs/mem.log` |

## 二、恢复只跑一条

```bash
bash /root/bin-ensure.sh      # 幂等：活着就跳过，死了就拉起，动作写进 ensure.log
```

验证要看**副作用**，不是看进程表：

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8903/   # 200 才算活
tail -3 /root/work/logs/ensure.log
tail -2 /root/work/logs/mem.log
```

## 三、给手机浏览器用的地址

局域网 IP **会变**（换热点、重连都会变），每次现取：

```bash
hostname -I | awk '{print $2}'      # 例：192.168.185.231
# → http://<那个IP>:8903
```

## 四、踩过的三个坑

### 1. 端口被看不见的进程占住

`8901` 起不来，`bind: EADDRINUSE`，但 `curl` 是 `000/exit 7`（没人 listen）。
无 root 时 `/proc/net/tcp` 读不到，`fuser`/`lsof` 也没装，**查不出是谁**。

```bash
python3 -c "import socket;s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind(('0.0.0.0',8903));print('可绑')"
```

处理方式：**换端口**，不要在这个问题上耗时间。重启手机会自然清掉。

### 2. 托管器显示 running，端口却是死的

进程存在但被 `SIGSTOP`（任务托管在内存降级时会暂停非 critical 任务），
或旧进程占着端口让新的空转。判定：

```bash
ps -o pid,stat,cmd -p <PID>     # STAT 是 T 就是被暂停
```

常驻服务提交时一定加 `--critical`，否则内存一降就被暂停。

### 3. `pgrep -f` 把自己算进去

```bash
pgrep -f 'bin-memwatch'    # 在只跑了这一条命令的 shell 里也会命中
```

判活永远看副作用（日志有没有新行、端口有没有 200），不要看 `pgrep`。

## 五、任务托管的两个注意

- `taskd` 默认 `max_workers = 2`，三个任务就排队。改法只能靠启动环境变量
  `TASKD_MAX_WORKERS=4`（`state/config.json` 本身不存在，默认值写死在 `common.py`）。
  **守护进程重启若没带这个变量，就会退回 2。**
- 内存低于阈值时托管会 `SIGSTOP` 非 critical 任务；`--critical` 免于此。

## 六、什么时候该停手

`MemAvailable` 低于 **1.5 GB** 就别再开新任务。
采样脚本会把这一刻的 `avail/free` 记进 `mem.log`——这是查"引擎为什么被杀"的唯一第一手证据。
