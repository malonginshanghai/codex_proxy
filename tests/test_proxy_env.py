"""Isolated tests: never invoke the real launchctl or change GUI networking."""
import argparse
import importlib.util
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

SPEC = importlib.util.spec_from_file_location(
    'proxy_env', Path(__file__).resolve().parents[1] / 'codex_proxy/scripts/proxy_env.py')
proxy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(proxy)


class ProxyTests(unittest.TestCase):
    def test_proxy_validation(self):
        self.assertEqual(proxy.checked_proxy('http://127.0.0.1:10887/'),
                         ('http://127.0.0.1:10887', '127.0.0.1', 10887))
        for value in ['socks5://localhost:1080', 'http://user:pass@localhost:80',
                      'http://localhost', 'http://localhost:80/path',
                      'http://localhost:99999', 'http://localhost:80?query=1']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                proxy.checked_proxy(value)

    def test_guard_shell_quotes_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            executable = root / 'launchctl'
            log = root / 'arguments'
            # A harmless stand-in records literal shell arguments.
            executable.write_text('#!/bin/bash\nif [ "$1" = getenv ]; then exit 1; fi\n'
                                  'printf "%s\\n" "$@" >> "$TEST_ARGUMENT_LOG"\n')
            executable.chmod(0o700)
            guard = root / 'guard.sh'
            value = "localhost,'quoted',$(touch SHOULD_NOT_EXIST); space"
            proxy.write_guard(guard, {'NO_PROXY': value})
            guard.write_text(guard.read_text().replace('/bin/launchctl', str(executable)))
            import os
            env = dict(os.environ, TEST_ARGUMENT_LOG=str(log))
            subprocess.run(['/bin/bash', str(guard)], cwd=root, env=env, check=True)
            self.assertEqual(log.read_text().splitlines(), ['setenv', 'NO_PROXY', value])
            self.assertFalse((root / 'SHOULD_NOT_EXIST').exists())

    def test_install_restore_and_failed_install_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            label = 'test.codex-proxy'
            target = home / 'Library/LaunchAgents' / (label + '.plist')
            target.parent.mkdir(parents=True)
            original_plist = plistlib.dumps({'Label': label, 'ProgramArguments': ['/bin/true']})
            target.write_bytes(original_plist)
            original_env = {key: None for key in proxy.KEYS}
            original_env.update(HTTPS_PROXY='http://localhost:8888', NO_PROXY='localhost,.internal')
            environment = dict(original_env)
            loaded = {label}
            generated = {}
            fail_bootstrap = [False]
            real_write = proxy.write_guard

            def write_guard(path, values):
                real_write(path, values)
                subprocess.run(['/bin/bash', '-n', str(path)], check=True)
                generated[str(path)] = values

            def fake_run(args, check=True):
                code, output = 0, ''
                if args[0] == '/bin/bash':
                    environment.update(generated[args[1]])
                elif args[0] == '/bin/launchctl':
                    action = args[1]
                    if action == 'print':
                        code = 0 if args[2].rsplit('/', 1)[-1] in loaded else 1
                    elif action == 'getenv':
                        value = environment[args[2]]
                        code, output = (1, '') if value is None else (0, value + '\n')
                    elif action == 'setenv':
                        environment[args[2]] = args[3]
                    elif action == 'unsetenv':
                        environment[args[2]] = None
                    elif action == 'bootout':
                        loaded.discard(args[2].rsplit('/', 1)[-1])
                    elif action == 'bootstrap':
                        if fail_bootstrap[0]:
                            fail_bootstrap[0] = False
                            raise subprocess.CalledProcessError(5, args)
                        loaded.add(plistlib.loads(Path(args[3]).read_bytes())['Label'])
                    else:
                        raise AssertionError(args)
                else:
                    raise AssertionError(args)
                if code and check:
                    raise subprocess.CalledProcessError(code, args)
                return subprocess.CompletedProcess(args, code, output, '')

            args = argparse.Namespace(proxy='http://127.0.0.1:10887', label=label, no_proxy=None)
            with patch.object(Path, 'home', return_value=home), \
                    patch.object(proxy, 'run', side_effect=fake_run), \
                    patch.object(proxy, 'write_guard', side_effect=write_guard), \
                    patch.object(proxy.socket, 'create_connection', return_value=MagicMock()):
                proxy.install(args)
                self.assertEqual(environment['HTTPS_PROXY'], args.proxy)
                self.assertEqual(environment['NO_PROXY'], original_env['NO_PROXY'])
                self.assertIn(label, loaded)
                backups = home / 'Library/Application Support/CodexProxySkill/backups'
                proxy.restore_backup(next(backups.iterdir()))
                self.assertEqual(environment, original_env)
                self.assertEqual(target.read_bytes(), original_plist)
                self.assertIn(label, loaded)
                fail_bootstrap[0] = True
                with self.assertRaises(subprocess.CalledProcessError):
                    proxy.install(args)
                self.assertEqual(environment, original_env)
                self.assertEqual(target.read_bytes(), original_plist)
                self.assertIn(label, loaded)


if __name__ == '__main__':
    unittest.main()
