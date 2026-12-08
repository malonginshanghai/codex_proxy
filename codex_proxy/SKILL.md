---
name: codex_proxy
description: 诊断和修复 macOS Codex 桌面版因缺少代理环境变量而反复 Reconnecting、workspace routing 或 rendezvous WebSocket 超时的问题；支持进程环境检查、LaunchAgent 持久化和回滚。用于用户要求 Codex 强制走代理或排查反复重连时。
---

# Codex 代理修复

目标：让桌面主进程及 Codex 子进程实际继承可用的 `HTTPS_PROXY`，恢复 workspace routing 连接，并让配置在重新登录后持续生效。

本技能名称按用户要求保留为 `codex_proxy`。仅适用于 macOS；不要把本次排障结论推广到所有版本、所有网络错误。

## 先判断是否命中

运行 `python3 scripts/proxy_env.py diagnose`（脚本路径相对本技能目录）。检查：系统代理、GUI launchctl 环境、桌面/CLI 进程的代理变量、已有代理 LaunchAgent，以及桌面日志。

已验证的故障组合：系统 HTTP/HTTPS 代理已开启，但桌面主进程和 Codex 子进程缺少 `HTTPS_PROXY`；日志反复出现 `websocket_error`、`timed_out`、`rendezvous unavailable`。仅在终端 `.zshrc` 给 `codex()` 加环境变量，不能保证 Dock/Finder 启动的桌面进程继承这些变量。

区分 GUI 启动环境和运行中进程环境：`launchctl setenv` 成功不代表已经运行的程序环境改变。不要只凭系统代理已开启、HTTP 返回 401 或 `launchctl getenv` 就宣称对话修复。

## 修复路径

1. 从系统代理和监听端口发现真实 HTTP 代理地址。`http://127.0.0.1:10887` 是原案例的地址，其他机器必须重新发现。`HTTPS_PROXY` 指向 HTTP CONNECT 代理时，URL 仍为 `http://...`。不要把 SOCKS 端口当 HTTP 端口。
2. 通过代理验证 HTTPS 可达，例如：
   ```bash
   curl --proxy http://127.0.0.1:实际端口 --noproxy '' --connect-timeout 10 --max-time 20 -I -sS https://chatgpt.com/ -o /dev/null -w 'CONNECT=%{http_connect} HTTP=%{http_code} TLS=%{ssl_verify_result}\n'
   ```
   非 2xx HTTP 业务响应仍可能证明网络可达，但不证明鉴权或 WebSocket 会话成功。保留 TLS 校验。
3. 用户授权修复后安装持久化任务：
   ```bash
   python3 scripts/proxy_env.py install --proxy http://127.0.0.1:实际端口
   ```
   若诊断发现已有管理代理环境的 LaunchAgent，先检查它的内容；用 `--label 原有Label` 替换同一任务，避免两套守护互相覆盖。脚本保留原 plist、GUI 环境及运行状态，输出备份目录。若旧任务还管理别的功能，先保留其独立职责，不可直接覆盖。
4. 必须让桌面主进程完全退出并重新打开一次。先告知用户当前窗口会短暂关闭。在任务仍在该应用内运行时，不直接杀父进程；将已准备好的重启动作交给独立、单次 launchd 任务，或在交付配置后让用户退出重开。参见 [重启与验收](references/restart-and-verification.md)。不要建立周期性自动重启守护。
5. 重新运行 `diagnose`，检查主进程和所有相关 Codex 子进程的实际环境；再检查新日志中是否出现 `connected to rendezvous` / `outcome=recovered`，最后通过一轮真实桌面对话确认重连是否消失。分开报告已验证项和未验证项。

## 持久化的关键规则

- 脚本设置大/小写 `HTTPS_PROXY`、`HTTP_PROXY`、`ALL_PROXY` 以及 `NO_PROXY`，使用登录 RunAtLoad 和每 30 秒维护的用户 LaunchAgent。
- GUI launchctl 环境也会被随后启动的其他应用继承。若用户只要求 Codex 专属代理，使用参考文件中的 `open --env` 启动方式，不安装全局环境守护；不要修改系统网络来扩大任务范围。
- 代理端口短暂不可用时保留代理环境，等待代理恢复；不要清空变量让后续 Codex 进程意外直连。代理客户端自身仍需正常运行，本技能不自动安装或切换代理服务。
- 新登录时多个任务的启动次序不保证；早于环境任务启动的应用仍可能缺少变量。需要消除这次序影响时，显式 `open --env` 启动应用，再检查实际进程。
- 不修改应用包、签名、认证文件或账号；不关闭证书验证；不打印完整 `ps eww`、shell 配置或认证内容，只输出代理字段，避免泄露其他环境变量中的密钥。

## 回滚

使用安装时打印的备份目录：

```bash
python3 scripts/proxy_env.py restore --backup '/完整路径/安装备份目录'
```

这会停用本次守护，恢复旧 plist、原运行状态及此前的 GUI 代理变量。已经运行的进程仍需重启才能继承恢复后的环境。不要修改不属于本次安装的其他代理配置。
