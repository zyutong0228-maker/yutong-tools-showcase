#!/usr/bin/env python3
"""Exercise the real launcher against an isolated fictional v10 DB, never the live DB."""
import json
import os
from pathlib import Path
import pty
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))


def available(port):
    with socket.socket() as sock:
        return sock.connect_ex(('127.0.0.1', port)) != 0


def wait_for(predicate, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.2)
    raise AssertionError('Timed out waiting for launcher state')


def run():
    if not all(available(port) for port in (8000, 5173)):
        raise SystemExit('8000/5173已有服务；拒绝启动测试，不停止它们。')
    with tempfile.TemporaryDirectory(prefix='fupan-startup-test-') as folder:
        root = Path(folder)
        os.environ['FUPAN_RUNTIME_FILE'] = str(root / 'unused-runtime.json')
        os.environ.pop('FUPAN_APPLICATION_MODE', None)
        from test_application_foundation import application_fixture
        target, _ = application_fixture(root)
        # No inherited provider credentials, user config or production runtime.
        env = {k: v for k, v in os.environ.items() if not k.startswith(('FUPAN_', 'APP_', 'AUTH_')) and not k.endswith(('API_KEY', 'API_TOKEN'))}
        env.update(HOME=str(root), FUPAN_RUNTIME_FILE=str(root / 'unused-runtime.json'),
                   FUPAN_DB_PATH=str(root / 'must-not-create.db'))
        command = ['bash', str(ROOT / '启动.command')]
        refused = subprocess.run(command, env=env, cwd=ROOT, capture_output=True, text=True, timeout=20)
        assert refused.returncode != 0 and '尚未激活' in refused.stdout + refused.stderr
        assert not (root / 'must-not-create.db').exists()
        env.update(FUPAN_DB_PATH=str(target.path), FUPAN_APPLICATION_MODE='true')
        with socket.socket() as occupied:
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            occupied.bind(('127.0.0.1', 8000)); occupied.listen()
            refused = subprocess.run(command, env=env, cwd=ROOT, capture_output=True, text=True, timeout=20)
            assert refused.returncode != 0 and '已有服务' in refused.stdout
            assert not available(8000)
        for crash in (False, True):
            master, slave = pty.openpty()
            proc = subprocess.Popen(command, cwd=ROOT, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            os.close(slave)
            output = bytearray()
            def ready():
                if select.select([master], [], [], .1)[0]:
                    try: output.extend(os.read(master, 65536))
                    except OSError: pass
                if proc.poll() is not None:
                    raise AssertionError('Launcher exited early: ' + output.decode(errors='replace'))
                return '服务已就绪'.encode() in output
            try:
                wait_for(ready)
                with urllib.request.urlopen('http://127.0.0.1:8000/api/auth/status', timeout=3) as response:
                    status = json.load(response)
                assert status['phase3'] and not status['authenticated']
                with urllib.request.urlopen('http://127.0.0.1:5173/api/auth/status', timeout=3) as response:
                    assert json.load(response)['server_boot_id'] == status['server_boot_id']
                if crash:
                    # Both ports were free before this child started; this is our backend.
                    listeners = subprocess.check_output(['lsof', '-t', '-nP', '-iTCP:8000', '-sTCP:LISTEN'], text=True).split()
                    assert len(listeners) == 1
                    os.kill(int(listeners[0]), signal.SIGTERM)
                else:
                    os.write(master, b'\n')
                code = proc.wait(timeout=20)
                assert code == (1 if crash else 0), code
                wait_for(lambda: all(available(port) for port in (8000, 5173)), seconds=10)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try: proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGTERM); proc.wait(timeout=10)
                os.close(master)
        print(json.dumps(dict(unactivatedRefused=True, originalUntouched=True, occupiedPortPreserved=True,
                              backendAndProxyReady=True, enterStopsBoth=True, backendExitStopsFrontend=True)))


if __name__ == '__main__':
    run()
