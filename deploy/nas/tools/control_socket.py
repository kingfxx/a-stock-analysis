"""Linux-only control channel on the container's private tmpfs."""
from contextlib import contextmanager
import socket
from pathlib import Path
from threading import Event, Thread


ADDRESS = '/tmp/investment-control/lifecycle.sock'
ACTIONS = ('live', 'ready', 'freeze', 'resume', 'prepared', 'activity')


def query(action):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
            client.settimeout(40 if action == 'freeze' else 3)
            client.connect(ADDRESS)
            client.sendall(action.encode('ascii'))
            payload = client.recv(1025)
            result = payload.decode('ascii') if 0 < len(payload) <= 1024 else 'unavailable'
    except (OSError, UnicodeError):
        result = 'unavailable'
    print(result)
    return 0 if result == 'ok' or (action == 'activity' and result.startswith('{')) else 1


@contextmanager
def listen(control):
    stop = Event()

    def process():
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            with conn:
                conn.settimeout(1)
                try:
                    action = conn.recv(64).decode('ascii')
                    result = control.command(action)
                    conn.sendall(result.encode('ascii'))
                except (OSError, UnicodeError):
                    continue

    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        directory = Path(ADDRESS).parent
        directory.mkdir(mode=0o700)
        listener.bind(ADDRESS)
        listener.listen(5)
        listener.settimeout(.2)
        thread = Thread(target=process, name='container-control', daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            Path(ADDRESS).unlink(missing_ok=True)
            directory.rmdir()
