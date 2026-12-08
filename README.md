# codex_proxy

一个用于诊断和修复 **macOS Codex 桌面版代理环境缺失**的 Codex 技能，也可以作为独立 Python 工具使用。

适用于这类现象：`Reconnecting…`、`workspace routing discovery failed`、rendezvous WebSocket 超时；系统代理已开启，但桌面主进程或 Codex 子进程没有继承 `HTTPS_PROXY`。

它来自一次实际排障：配置 GUI 启动环境并重启应用后，主进程及 Codex 子进程带上代理，日志恢复到 `connected to rendezvous`。**这是一种针对特定原因的修复方法，不是所有重连错误的通用解决方案。** 不同应用版本、鉴权、代理规则和网络状况都可能产生类似错误。

## 工作原理

终端里的代理变量不一定传给从 Dock/Finder 打开的桌面应用。这个项目检查三层状态：

1. macOS 系统代理配置。
2. GUI launchctl 启动环境。
3. 已运行的桌面主进程及 Codex 子进程环境。

经确认需要修复时，创建用户级 LaunchAgent：登录后设置代理变量，每 30 秒维护一次。代理短暂退出时保留配置。随后正常退出并重开桌面应用，让新进程继承环境。

`launchctl setenv` 不会修改已运行进程的环境，因此仅设置变量而不重启应用通常不足以验证修复。

## 环境要求

- macOS，当前用户已登录图形界面。
- Python 3.8+，仅使用标准库。
- 一个已运行的 HTTP CONNECT 代理。此工具不提供代理节点，也不安装代理客户端。
- 使用 Codex 技能的方式需要 Codex 支持本地技能；直接运行 Python 工具不需要模型调用。

## 安装技能

```bash
git clone https://github.com/malonginshanghai/codex_proxy.git
cd codex_proxy
```

将仓库中的 **`codex_proxy/` 子目录**复制到技能目录；不要把整个仓库当作技能目录：

```bash
python3 - <<'PY'
import os
import shutil
from pathlib import Path
root = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
target = root / 'skills' / 'codex_proxy'
if target.exists():
    raise SystemExit(f'目标已存在，请先检查现有技能：{target}')
target.parent.mkdir(parents=True, exist_ok=True)
shutil.copytree('codex_proxy', target)
print(f'已安装：{target}')
PY
```

让 Codex 重新发现本地技能后，在聊天中使用：

```text
使用 $codex_proxy 检查 Codex 桌面版的代理环境，修复反复重连并验证配置。
```

技能名称按原始命名保留为 `codex_proxy`。某些技能校验器只接受连字符命名；遇到这类兼容性要求时，同时将文件夹、`SKILL.md` 的 name 和 `agents/openai.yaml` 中的调用名改为 `codex-proxy`。

## 直接使用工具

以下命令在仓库根目录执行，不需要 `sudo`。

### 1. 只读诊断

```bash
python3 codex_proxy/scripts/proxy_env.py diagnose
```

诊断仅输出代理相关环境字段，避免输出完整进程环境。输出仍可能含有本地用户名、应用路径及内网 bypass 条目，分享日志前请检查。

### 2. 确认实际代理地址

查看系统代理和代理客户端设置，确定 **HTTP 端口**。下面的 `10887` 仅为示例，不能直接套用到所有机器：

```bash
curl --proxy http://127.0.0.1:10887 --noproxy '' \
  --connect-timeout 10 --max-time 20 -I -sS https://chatgpt.com/ \
  -o /dev/null -w 'CONNECT=%{http_connect} HTTP=%{http_code} TLS=%{ssl_verify_result}\n'
```

HTTPS 目标经过 HTTP CONNECT 代理时，`HTTPS_PROXY` 的值仍使用 `http://host:port`。不要填 SOCKS 端口。安装器只支持不带账号密码的 HTTP 代理地址。HTTP 401/403 等响应只能帮助判断网络路径，不能证明对话或 WebSocket 会话成功。

### 3. 安装持久化环境

```bash
python3 codex_proxy/scripts/proxy_env.py install \
  --proxy http://127.0.0.1:10887
```

安装器会检查端口是否可连接，备份旧配置，设置大小写代理变量，并加载 LaunchAgent。它保留现有 GUI `NO_PROXY`；没有现有值时使用 loopback bypass。安装输出会包含 **Backup** 路径，请保存，以便回滚。

**作用范围：GUI launchctl 环境会影响之后启动的其他 GUI 应用。** 如果只希望 Codex 使用代理，可采用 [显式环境启动方式](codex_proxy/references/restart-and-verification.md)，不安装全局环境守护。

如果发现旧的 Codex 代理 LaunchAgent，工具会拒绝创建第二套冲突守护。先检查其职责；仅在确认可以替换时指定原 Label：

```bash
python3 codex_proxy/scripts/proxy_env.py install \
  --proxy http://127.0.0.1:10887 --label 原有任务Label
```

### 4. 重启并验证

保存正在进行的工作，完全退出 Codex，再重新打开。工具不会自动重启或强制终止应用。

```bash
python3 codex_proxy/scripts/proxy_env.py diagnose
```

验证主进程与 Codex 子进程均持有正确的 `HTTPS_PROXY`；查看新桌面日志是否恢复 workspace routing；最后发送一条真实消息确认本轮对话能正常完成。

登录时各启动任务没有严格先后保证。如果应用早于代理环境任务启动，仍可能缺少变量，使用显式 `open --env` 启动可避免这一启动次序问题。完整步骤见 [重启与验收](codex_proxy/references/restart-and-verification.md)。

### 5. 回滚

用安装输出的真实备份路径：

```bash
python3 codex_proxy/scripts/proxy_env.py restore --backup '/安装时输出的完整备份路径'
```

回滚恢复先前的 plist、加载状态和 GUI 代理变量。运行中的应用需要重启才能继承恢复后的环境。脚本和备份文件保留在用户 Library 中，不会递归清理其他配置。

## 文件与验证

```text
codex_proxy/
  SKILL.md
  agents/openai.yaml
  scripts/proxy_env.py
  references/restart-and-verification.md
tests/test_proxy_env.py
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖代理 URL 校验、shell 参数引用、环境持久化及回滚逻辑，使用临时目录和模拟 launchctl，不修改真实 GUI 代理设置。实际桌面网络连接需要在目标 macOS 上另行验收。

欢迎通过 Issues 提供应用版本、已脱敏的报错和复现步骤。不要上传认证文件、访问令牌或完整进程环境。

## License

MIT。此项目由社区提供，与 OpenAI 无隶属或官方支持关系。
