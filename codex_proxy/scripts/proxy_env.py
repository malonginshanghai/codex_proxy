#!/usr/bin/env python3
"""macOS GUI proxy environment: diagnose, install a LaunchAgent, restore backup."""
import argparse
import datetime
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shlex
import socket
import subprocess
import sys
from urllib.parse import urlsplit

PROXY_KEYS = ('HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY',
              'https_proxy', 'http_proxy', 'all_proxy')
KEYS = PROXY_KEYS + ('NO_PROXY', 'no_proxy')
DEFAULT_LABEL = 'com.local.codex-proxy-env'


def run(args, check=True):
    return subprocess.run(args, text=True, capture_output=True, check=check)


def domain():
    return 'gui/' + str(os.getuid())


def get_env(key):
    result = run(['/bin/launchctl', 'getenv', key], check=False)
    return result.stdout.rstrip('\n') if result.returncode == 0 else None


def label_checked(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{1,120}', value):
        raise ValueError('Invalid LaunchAgent label')
    return value


def masked(value):
    if value is None:
        return '(unset)'
    return re.sub(r'(://)[^/@\s]+@', r'\1[credentials]@', value)


def agent_path(label):
    return Path.home() / 'Library/LaunchAgents' / (label_checked(label) + '.plist')


def related_agents():
    root = Path.home() / 'Library/LaunchAgents'
    return sorted(p for p in root.glob('*.plist')
                  if 'codex' in p.name.lower() and 'proxy' in p.name.lower())


def diagnose(_args):
    print('System proxy:')
    result = run(['/usr/sbin/scutil', '--proxy'], check=False)
    for line in result.stdout.splitlines():
        if re.search(r'\b(?:HTTPS?|SOCKS)(?:Enable|Port|Proxy)\s*:', line):
            print(line.strip())
    print('\nGUI launch environment:')
    for key in KEYS:
        print(key + '=' + masked(get_env(key)))
    print('\nRelated LaunchAgents:')
    for path in related_agents():
        data = plistlib.loads(path.read_bytes())
        label = data.get('Label', path.stem)
        result = run(['/bin/launchctl', 'print', domain() + '/' + label], check=False)
        print(str(path), 'loaded=' + str(result.returncode == 0))
        for line in result.stdout.splitlines():
            if 'last exit code' in line:
                print(line.strip())
    print('\nDesktop and Codex processes (proxy fields only):')
    result = run(['/bin/ps', '-axo', 'pid=,ppid=,comm='])
    for line in result.stdout.splitlines():
        fields = line.strip().split(None, 2)
        if len(fields) != 3:
            continue
        pid, parent, command = fields
        if not (re.search(r'/(?:ChatGPT|Codex)\.app/Contents/MacOS/[^/]+$', command)
                or command.endswith('/CodexCLI.app/Contents/MacOS/codex')):
            continue
        info = run(['/bin/ps', 'eww', '-p', pid, '-o', 'command='], check=False)
        pairs = re.findall(r'(?:^|\s)(' + '|'.join(KEYS) + r')=([^\s]*)', info.stdout)
        print(json.dumps({'pid': pid, 'ppid': parent, 'command': command,
                          'proxy': {k: masked(v) for k, v in pairs}}, ensure_ascii=False))
    print('\nLogs: ~/Library/Logs/com.openai.codex (inspect newest desktop log separately).')


def checked_proxy(value):
    url = urlsplit(value)
    if (url.scheme != 'http' or not url.hostname or not url.port
            or url.username is not None or url.password is not None
            or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('Use http://host:port without credentials, query, or path')
    return value.rstrip('/'), url.hostname, url.port


def write_guard(path, values):
    lines = ['#!/bin/bash', 'set -eu',
             '# Keep GUI environment stable when the proxy temporarily restarts.']
    for key, value in values.items():
        quoted = shlex.quote(value)
        lines += [
            'current=$(/bin/launchctl getenv ' + key + ' 2>/dev/null || true)',
            'if [ "$current" != ' + quoted + ' ]; then',
            '  /bin/launchctl setenv ' + key + ' ' + quoted,
            'fi',
        ]
    path.write_text('\n'.join(lines) + '\n')
    path.chmod(0o700)


def install(args):
    proxy, host, port = checked_proxy(args.proxy)
    label = label_checked(args.label)
    target = agent_path(label)
    conflicts = [str(p) for p in related_agents() if p != target]
    if conflicts:
        raise ValueError('Inspect existing proxy agents first; reuse their --label when appropriate: '
                         + ', '.join(conflicts))
    with socket.create_connection((host, port), timeout=5):
        pass
    bypass = args.no_proxy
    if bypass is None:
        bypass = get_env('NO_PROXY')
        if bypass is None:
            bypass = get_env('no_proxy')
        if bypass is None:
            bypass = 'localhost,127.0.0.1,::1'
    if any(c in bypass for c in '\n\r\x00'):
        raise ValueError('NO_PROXY must be a single line')
    values = {k: proxy for k in PROXY_KEYS}
    values.update(NO_PROXY=bypass, no_proxy=bypass)
    root = Path.home() / 'Library/Application Support/CodexProxySkill'
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = root / 'backups' / stamp
    backup.mkdir(parents=True, mode=0o700)
    loaded = run(['/bin/launchctl', 'print', domain() + '/' + label], check=False).returncode == 0
    state = {'label': label, 'old_loaded': loaded,
             'old_plist': target.exists(), 'environment': {k: get_env(k) for k in KEYS}}
    if target.exists():
        (backup / 'original.plist').write_bytes(target.read_bytes())
    (backup / 'state.json').write_text(json.dumps(state, indent=2))
    (backup / 'state.json').chmod(0o600)
    # Versioned scripts avoid overwriting the script referenced by a prior installation.
    guard = root / ('ensure-proxy-' + stamp + '.sh')
    write_guard(guard, values)
    state['guard'] = str(guard)
    (backup / 'state.json').write_text(json.dumps(state, indent=2))
    log = Path.home() / 'Library/Logs/CodexProxySkill'
    log.mkdir(parents=True, exist_ok=True)
    data = {'Label': label, 'ProgramArguments': ['/bin/bash', str(guard)],
            'RunAtLoad': True, 'StartInterval': 30, 'LimitLoadToSessionType': 'Aqua',
            'ProcessType': 'Background', 'StandardOutPath': str(log / 'environment.log'),
            'StandardErrorPath': str(log / 'environment.err.log')}
    print('Backup:', backup, flush=True)
    try:
        if loaded:
            run(['/bin/launchctl', 'bootout', domain() + '/' + label])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(plistlib.dumps(data))
        target.chmod(0o644)
        run(['/bin/bash', str(guard)])
        run(['/bin/launchctl', 'bootstrap', domain(), str(target)])
        for key, value in values.items():
            if get_env(key) != value:
                raise RuntimeError('GUI environment verification failed: ' + key)
    except Exception:
        print('Install failed; rolling back from', backup, file=sys.stderr)
        restore_backup(backup)
        raise
    print('Installed:', target)
    print('This applies to future GUI processes. Restart the desktop once and verify actual process environments.')


def restore_backup(backup):
    state = json.loads((backup / 'state.json').read_text())
    label = label_checked(state['label'])
    target = agent_path(label)
    loaded = run(['/bin/launchctl', 'print', domain() + '/' + label], check=False).returncode == 0
    if loaded:
        run(['/bin/launchctl', 'bootout', domain() + '/' + label])
    if state['old_plist']:
        target.write_bytes((backup / 'original.plist').read_bytes())
    elif target.exists():
        target.unlink()
    for key in KEYS:
        value = state['environment'][key]
        if value is None:
            run(['/bin/launchctl', 'unsetenv', key])
        else:
            run(['/bin/launchctl', 'setenv', key, value])
    if state['old_loaded'] and state['old_plist']:
        run(['/bin/launchctl', 'bootstrap', domain(), str(target)])
    print('Restored prior configuration. Existing processes need a restart to inherit it.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('diagnose', help='read-only inspection')
    setup = commands.add_parser('install', help='persist GUI proxy environment; does not restart apps')
    setup.add_argument('--proxy', required=True)
    setup.add_argument('--label', default=DEFAULT_LABEL)
    setup.add_argument('--no-proxy', help='default: preserve existing GUI bypass or use loopback')
    restore = commands.add_parser('restore', help='restore an installation backup')
    restore.add_argument('--backup', required=True, type=Path)
    args = parser.parse_args()
    if platform.system() != 'Darwin':
        parser.error('This helper supports macOS only')
    if args.command == 'diagnose':
        diagnose(args)
    elif args.command == 'install':
        install(args)
    else:
        restore_backup(args.backup)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as error:
        # Avoid printing subprocess argument lists, which can contain proxy bypass secrets.
        print('Error:', type(error).__name__, str(error) if isinstance(error, ValueError) else
              'operation failed; inspect the printed backup path and local state', file=sys.stderr)
        sys.exit(1)
