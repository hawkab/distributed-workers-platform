#!/usr/bin/env python3
"""Bring up the dedicated gateway after database recovery and verify local readiness."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request


GATEWAY = 'fleet-worker-gateway.service'
LOCAL_URL = 'http://127.0.0.1:18220/healthz'
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
# The observed cold boot includes up to two minutes of Docker startup and WAL replay.
COOLDOWN = 300


def health():
    try:
        with LOCAL_HTTP.open(LOCAL_URL, timeout=10) as response:
            payload = json.load(response)
            return 'ok' if isinstance(payload, dict) and payload.get('status') == 'ok' else 'unexpected'
    except urllib.error.HTTPError as error:
        return 'database' if error.code == 503 else 'http_error'
    except (OSError, ValueError):
        return 'unreachable'


def command(*args):
    return subprocess.run(args, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=15)


def database_ready():
    return command('docker', 'exec', 'fleet-postgres', 'pg_isready', '-q',
                   '-U', 'fleet_workers', '-d', 'fleet_workers').returncode == 0


def ensure_containers():
    for name in ('fleet-postgres', 'fleet-rabbitmq'):
        result = command('docker', 'inspect', '-f', '{{.State.Status}}', name)
        if result.returncode == 0 and result.stdout.strip() in ('exited', 'created'):
            if command('docker', 'start', name).returncode:
                raise RuntimeError('container start failed: ' + name)


def wait_database():
    # Keep one pre-start process during WAL replay. PostgreSQL owns recovery.
    while True:
        try:
            ensure_containers()
            if database_ready():
                return
        except subprocess.TimeoutExpired:
            pass
        time.sleep(5)


def store(path, state):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state) + '\n')
    os.replace(tmp, path)


def unit_state(unit):
    result = command('systemctl', 'show', '-p', 'ActiveState', '--value', unit)
    return result.stdout.strip() if result.returncode == 0 else 'unknown'


def repair(action, unit, state, path):
    state.update(last_action=time.time(), action=action, unit=unit)
    store(path, state)
    subprocess.run(['systemctl', '--no-block', action, unit], check=True)
    print('requested', action, unit, flush=True)


def check(path):
    state = json.loads(path.read_text()) if path.exists() else {}
    ensure_containers()
    result = health()
    if result == 'ok' and unit_state('nginx.service') in ('failed', 'inactive'):
        result = 'proxy_down'
    if result == 'ok':
        if state.get('failures'):
            print('gateway recovered', flush=True)
        if state.get('status') != 'ok':
            store(path, {'status': 'ok', 'failures': 0})
        return
    failures = state.get('failures', 0) + 1
    state.update(status=result, failures=failures)
    store(path, state)
    if failures < 3 or time.time() - state.get('last_action', 0) < COOLDOWN:
        return
    if result == 'proxy_down':
        # nginx.service runs its own configuration test in ExecStartPre with
        # access to its log and PID files. The checker's filesystem is read-only.
        repair('start', 'nginx.service', state, path)
        return
    if not database_ready():
        print('waiting for fleet database readiness')
        return
    if result == 'database':
        sql = command('docker', 'exec', 'fleet-postgres', 'psql', '-XAt', '-U',
                      'fleet_workers', '-d', 'fleet_workers', '-c', 'SELECT 1')
        if sql.returncode or sql.stdout.strip() != '1':
            return
    if unit_state(GATEWAY) in ('active', 'inactive', 'failed'):
        repair('restart', GATEWAY, state, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['wait-db', 'local'])
    args = parser.parse_args()
    if args.mode == 'wait-db':
        wait_database()
    else:
        check(Path(os.environ['STATE_DIRECTORY']) / 'status.json')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print('recovery check failed:', type(error).__name__, file=sys.stderr)
        sys.exit(1)
