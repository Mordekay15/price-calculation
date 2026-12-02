"""Runs one call for ``core.cutting_stock._in_process`` in its own process.

Reads a pickled ``(function, args, kwargs)`` from stdin and writes a pickled
``(True, result)``, or ``(False, error)``, to stdout. The parent stops it if
it takes too long."""

import pickle
import sys


def main() -> None:
    fn, args, kwargs = pickle.load(sys.stdin.buffer)
    try:
        answer = (True, fn(*args, **kwargs))
    except Exception as exc:            # noqa: BLE001 — the parent logs it
        answer = (False, repr(exc))
    sys.stdout.buffer.write(pickle.dumps(answer))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
