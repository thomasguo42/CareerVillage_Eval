#!/usr/bin/env python3

import os
import sys
import time
import signal
import subprocess

VENV_DIR = 'venv'
PID_FILE = 'app.pid'
LOG_DIR = 'logs'
LOG_FILE = os.path.join(LOG_DIR, 'app.log')


def venv_python_path():
    return os.path.join(VENV_DIR, 'bin', 'python')


def venv_pip_path():
    return os.path.join(VENV_DIR, 'bin', 'pip')


def ensure_dirs():
    os.makedirs(LOG_DIR, exist_ok=True)


def create_venv_if_not_exists():
    if not os.path.exists(VENV_DIR):
        print('Creating virtual environment...')
        subprocess.run([sys.executable, '-m', 'venv', VENV_DIR], check=True)


def install_requirements():
    pip_path = venv_pip_path()
    if os.path.exists(pip_path):
        print('Installing requirements...')
        subprocess.run([pip_path, 'install', '-r', 'requirements.txt'], check=True)


def is_process_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists but we don't have permission to signal it
        return True
    else:
        return True


def read_existing_pid() -> int | None:
    if not os.path.exists(PID_FILE):
        return None
    try:
        with open(PID_FILE, 'r') as f:
            return int(f.read().strip())
    except Exception:
        return None


def write_pid(pid: int) -> None:
    with open(PID_FILE, 'w') as f:
        f.write(str(pid))


def start():
    ensure_dirs()
    create_venv_if_not_exists()
    install_requirements()

    existing_pid = read_existing_pid()
    if existing_pid and is_process_running(existing_pid):
        print(f'Already running with PID {existing_pid}')
        return

    python_path = venv_python_path()
    if not os.path.exists(python_path):
        raise RuntimeError('Virtualenv python not found. Failed to initialize venv?')

    log_fp = open(LOG_FILE, 'a')
    env = os.environ.copy()
    env['PYTHONUNBUFFERED'] = '1'

    print('Starting Flask app in background...')
    # Detach using setsid so process survives terminal/IDE closure
    process = subprocess.Popen(
        [python_path, 'app.py'],
        stdout=log_fp,
        stderr=log_fp,
        stdin=subprocess.DEVNULL,
        preexec_fn=os.setsid,
        env=env,
    )

    write_pid(process.pid)
    print(f'Started. PID: {process.pid}. Logs: {LOG_FILE}')


def stop(timeout_seconds: int = 15):
    pid = read_existing_pid()
    if not pid:
        print('Not running (no PID file).')
        return

    if not is_process_running(pid):
        print('Stale PID file found. Removing.')
        try:
            os.remove(PID_FILE)
        except FileNotFoundError:
            pass
        return

    print(f'Stopping PID {pid}...')
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        print('Process already exited.')
    except Exception as e:
        print(f'Error sending SIGTERM: {e}')

    # Wait up to timeout for clean exit
    start_wait = time.time()
    while time.time() - start_wait < timeout_seconds:
        if not is_process_running(pid):
            break
        time.sleep(0.5)

    if is_process_running(pid):
        print('Forcing stop with SIGKILL...')
        try:
            os.killpg(pid, signal.SIGKILL)
        except Exception as e:
            print(f'Error sending SIGKILL: {e}')

    try:
        os.remove(PID_FILE)
    except FileNotFoundError:
        pass
    print('Stopped.')


def status():
    pid = read_existing_pid()
    if pid and is_process_running(pid):
        print(f'Running. PID: {pid}. Logs: {LOG_FILE}')
    else:
        print('Not running.')


def restart():
    stop()
    start()


def run_foreground():
    """Preserve original behavior: create venv, install deps, then run in foreground."""
    create_venv_if_not_exists()
    install_requirements()
    python_path = venv_python_path()
    print('Starting Flask app (foreground)...')
    subprocess.run([python_path, 'app.py'], check=False)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'foreground'
    if cmd == 'start':
        start()
    elif cmd == 'stop':
        stop()
    elif cmd == 'status':
        status()
    elif cmd == 'restart':
        restart()
    elif cmd == 'foreground':
        run_foreground()
    else:
        print('Usage: python run.py [start|stop|status|restart|foreground]')


if __name__ == '__main__':
    main()