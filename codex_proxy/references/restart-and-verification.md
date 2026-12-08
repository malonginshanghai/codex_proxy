# 重启与验收

## 定位应用

不要根据应用显示名称推断路径或 bundle ID。原案例 UI 是 Codex，实际路径却是 `/Applications/ChatGPT.app`，其 `CFBundleIdentifier` 为 `com.openai.codex`。

用 `ps -axo pid,ppid,comm` 定位主进程，再用 Python `plistlib` 读取其应用包 `Contents/Info.plist` 中的 bundle ID。不要直接输出完整进程环境或敏感配置。

## 重启前的准备

持久化任务必须已成功加载、退出码为 0。代理客户端端口须在监听；新进程需要的环境已写入 GUI launchctl。告知用户重启会短暂关闭当前窗口，并避免打断无关的长任务。

正常退出应用，等待主进程消失，再 `open` 打开。若没有正常退出，不强制 kill 或循环尝试，报告阻碍并保留配置。

原案例操作形状如下；实际使用时替换已探测的应用路径、bundle ID 和端口：

```bash
osascript -e 'tell application id "com.openai.codex" to quit'
# 确认原主进程已经退出后，才执行下面的启动。
open -a '/Applications/ChatGPT.app' \
  --env HTTPS_PROXY=http://127.0.0.1:实际端口 \
  --env HTTP_PROXY=http://127.0.0.1:实际端口 \
  --env ALL_PROXY=http://127.0.0.1:实际端口 \
  --env https_proxy=http://127.0.0.1:实际端口 \
  --env http_proxy=http://127.0.0.1:实际端口 \
  --env all_proxy=http://127.0.0.1:实际端口 \
  --env NO_PROXY=localhost,127.0.0.1,::1 \
  --env no_proxy=localhost,127.0.0.1,::1
```

`open --env` 仅能影响新启动的进程，不会修改仍在运行的实例；以本机 `open -h` 确认支持该选项。已存在的 bypass 应合并保留，尤其是公司内网条目。不要无条件用例子里的 bypass 覆盖用户配置。

只想 Codex 走代理时，可把上述显式环境启动保存在用户选择的位置作为启动器，并始终经它启动；不设置全局 launchctl 环境。此方案不保证直接点 Dock 也会带环境。

## 在当前桌面内安排自身重启

重启父应用可能中断正在执行本任务的工具链。可以先把准备好的重启和验证脚本保存到用户 Library/Application Support 下，然后创建独立的一次性 launchd job：

- 使用独立 Label；`ProgramArguments` 是绝对脚本/解释器路径；`RunAtLoad=true`；不设置 `KeepAlive` 或 `StartInterval`。
- 脚本先等待短暂交付窗口（如 30 秒），再正常退出旧应用、等待退出、通过 `open --env` 启动。
- 使用 `launchctl bootstrap gui/$(id -u) /绝对路径/任务.plist` 启动；不依赖当前应用的子 shell 或长期 sleep。
- 启动后检查新主进程及子进程的代理环境，将结果写到用户可访问的报告文件。超时或退出失败时记录结果并停止，不无限重试。
- 等到观察到结果才能声称重启成功；如果交付早于重启，明确说“已安排”，下一轮再检查结果。一次性任务完成后可 bootout；不将其放入登录启动目录。

## 验收标准

| 层次 | 证据 | 能说明什么 |
|---|---|---|
| 代理网络 | CONNECT 成功、TLS 验证通过、接口返回响应 | 网络路径可达 |
| 启动配置 | LaunchAgent 已加载，last exit code = 0，launchctl 变量正确 | 后续 GUI 启动环境已配置 |
| 进程继承 | 新主进程、Codex 子进程都持有正确 HTTPS_PROXY | 实际应用进程带代理 |
| workspace routing | 新日志显示 connected to rendezvous、outcome=recovered | 路由连接已恢复 |
| 桌面对话 | 用户发一条消息且正常完成，无原先重连现象 | 本轮端到端验证通过 |

`attempt=3` 可能指本地执行器启动重试；`connectionAttempt=1` 才可能指它的连接尝试。不要混淆并声称启动全过程一次成功。`ENOENT`、认证失败、代理规则拦截等也可能是独立问题。

## 已验证案例（2026-11-17）

系统 HTTP/HTTPS 代理为 `127.0.0.1:10887`，SOCKS 为另一个端口。旧代理 LaunchAgent 存在但未加载；桌面主进程及 Codex 子进程没有代理环境。旧脚本还会在端口短暂关闭时清空变量，并自动重启应用。

修复为稳定维护 GUI 环境的 LaunchAgent，去掉清空环境和周期性重启逻辑。独立单次任务正常重启应用，显式带入代理环境。复查确认新主进程与两个 Codex 子进程继承正确变量，日志出现 `connected to rendezvous` 和 `outcome=recovered`。这是本技能方法的实测依据，不保证消除所有来源的重连。
