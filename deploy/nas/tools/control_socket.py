"""Linux-only control channel, private to the container network namespace."""
from contextlib import contextmanager
import socket
from threading import Event, Thread


ADDRESS = b'\0investment.lifecycle.v1'
ACTIONS = ('live', 'ready', 'freeze', 'resume', 'prepared')


def query(action):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
            client.settimeout(40 if action == 'freeze' else 3)
            client.connect(ADDRESS)
            client.sendall(action.encode('ascii'))
            result = client.recv(64).decode('ascii') or 'unavailable'
    except (OSError, UnicodeError):
        result = 'unavailable'
    print(result)
    return 0 if result == 'ok' else 1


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
