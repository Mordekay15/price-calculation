"""STEP models read in a separate process, with a time limit.

Open CASCADE (``OCP``) is native code: a damaged or huge model can hang it,
or crash the process it runs in. Read in the app's own process, that would
stop the page for everyone using the server. So the page reads models through
here: each job runs in a new Python process (``python -m core.step_worker``)
that gets the file's bytes on its standard input and hands back a pickled
result on its standard output. A job that takes longer than its limit is
killed, and a crashed one only ends its own process; either way the caller
gets a ``StepJobError`` with a message for the card.

Only plain results cross over: the ``ReadResult`` without its 3D bodies, and
a body's preview mesh. The bodies themselves stay in the worker.

The limits are ``STEP_READ_TIMEOUT_S`` (reading and unfolding a model,
300 s by default) and ``STEP_MESH_TIMEOUT_S`` (a 3D preview, 120 s)."""

from __future__ import annotations

import logging
import os
import pickle
import subprocess
import sys
from pathlib import Path

_log = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parent.parent


def _env_seconds(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


READ_TIMEOUT_S = _env_seconds("STEP_READ_TIMEOUT_S", 300)
MESH_TIMEOUT_S = _env_seconds("STEP_MESH_TIMEOUT_S", 120)


class StepJobError(Exception):
    """The job timed out or its process failed; the message says so, in Finnish."""


def timed_out(seconds: int) -> str:
    return f"STEP-mallin lukeminen keskeytettiin, koska se kesti yli {seconds} s."


CRASHED = "STEP-mallin lukeminen epäonnistui."


# ── The page's side ───────────────────────────────────────────────────────────

def _run(job: dict, timeout: int):
    """Run ``job`` in a new process and return its result."""
    try:
        done = subprocess.run([sys.executable, "-m", "core.step_worker"],
                              input=pickle.dumps(job), capture_output=True,
                              cwd=_ROOT, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        _log.warning("STEP %s of %s took over %s s", job["kind"], job.get("name"), timeout)
        raise StepJobError(timed_out(timeout)) from None
    except OSError as exc:
        _log.warning("STEP worker did not start: %s", exc)
        raise StepJobError(CRASHED) from exc
    if done.returncode != 0 or not done.stdout:
        detail = done.stderr.decode("utf-8", "replace").strip().splitlines()
        _log.warning("STEP %s of %s failed (exit %s): %s", job["kind"], job.get("name"),
                     done.returncode, detail[-1] if detail else "no output")
        raise StepJobError(CRASHED)
    return pickle.loads(done.stdout)


def read_step_file(data: bytes, file_id: str, name: str, k_factor: float | None = None,
                   *, timeout: int | None = None):
    """``core.readers.read_step_file`` in a worker process: the ReadResult,
    its model's bodies let go (``StepPart.shape`` is None). A model that
    times out or crashes its worker comes back with that problem, like any
    model that can't be read."""
    from core import step
    from core.model import ReadResult

    job = {"kind": "read", "data": data, "file_id": file_id, "name": name, "k": k_factor}
    try:
        return _run(job, timeout or READ_TIMEOUT_S)
    except StepJobError as exc:
        model = step.StepModel(name=name, problems=[str(exc)])
        return ReadResult(file_id, problems=list(model.problems), record=(model, {}))


def mesh(data: bytes, name: str, key: str, *, timeout: int | None = None
         ) -> tuple[list, list, list]:
    """``(vertices, triangles, edge lines)`` of the model's body ``key``, for
    the 3D preview, made in a worker process. Raises ``StepJobError``."""
    job = {"kind": "mesh", "data": data, "name": name, "key": key}
    return _run(job, timeout or MESH_TIMEOUT_S)


# ── The worker's side ─────────────────────────────────────────────────────────

def _do(job: dict):
    from core import readers, step

    if job["kind"] == "read":
        res = readers.read_step_file(job["data"], job["file_id"], job["name"], job["k"])
        for part in res.record[0].parts:
            part.shape = None             # native bodies don't cross over
        return res
    if job["kind"] == "mesh":
        model = step.read_step(job["data"], job["name"])
        body = next((p.shape for p in model.parts if p.key == job["key"]), None)
        if body is None:
            return [], [], []
        verts, tris = step.mesh(body)
        return verts, tris, step.outline(body)
    if job["kind"] == "sleep":            # for the tests: a job that hangs
        import time
        time.sleep(job["seconds"])
        return None
    if job["kind"] == "crash":            # for the tests: a job that dies
        os._exit(3)
    raise ValueError(f"unknown job {job['kind']!r}")


def main() -> None:
    job = pickle.loads(sys.stdin.buffer.read())
    # Open CASCADE prints its own messages to standard output; they go to
    # standard error, so the output holds the result alone.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    result = _do(job)
    out.write(pickle.dumps(result))
    out.flush()


if __name__ == "__main__":
    main()
