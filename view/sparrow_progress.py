"""The nesting job: Sparrow nests the groups in a worker thread of the
session, not in the page run, so the page answers every click at once while
it works. Each finished group's result goes straight into the results
(``dxf_nesting``'s cache), and the page is drawn again to show it.

``NestingJob.add`` queues groups (the calculate buttons, a group's
"Laske uudelleen"); a group already queued or under way is not queued twice,
and groups added while one runs wait their turn. ``render_status`` draws the
job's **Keskeytä laskenta** button beside the calculate button on Nestaus
(the progress bar is in the place of the group being nested), and on
every screen draws the page again as groups finish; the button sets ``cancel``, the nesting kills its
Sparrow processes (``core.sparrow.Cancelled``), and the groups still queued
are dropped (what was finished is kept)."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import streamlit as st

from core.sparrow import Cancelled

BACKGROUND = "dxf_sparrow_background"   # {"job": NestingJob}: the session's nesting
STOP_KEY = "dxf_sparrow_stop"

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Task:
    """One group to nest: ``run(progress, cancel)`` returns its cache entry
    (or None when it can't be nested), stored under ``sig``."""

    sig: str
    label: str
    run: Callable[["SparrowProgress", threading.Event], dict | None]


class NestingJob:
    """The groups queued for nesting, nested one after another in a worker
    thread. Results go into ``cache`` (the session's dict, shared by
    reference). Only plain objects are used in the thread: it has no
    Streamlit session."""

    def __init__(self, cache: dict) -> None:
        self.cache = cache
        self.progress = SparrowProgress()
        self.cancel = threading.Event()
        self.errors: dict[str, str] = {}        # sig: why its nesting failed
        self.done = 0                           # groups finished so far
        self._lock = threading.Lock()
        self._queue: deque[Task] = deque()
        self._current: Task | None = None
        self._active = False                    # the worker thread is running

    def add(self, tasks: list[Task]) -> None:
        """Queue ``tasks`` (those not already queued or under way) and start
        the worker if it isn't running."""
        with self._lock:
            pending = self._pending_sigs()
            for task in tasks:
                if task.sig not in pending:
                    self.errors.pop(task.sig, None)
                    self._queue.append(task)
                    pending.add(task.sig)
            if self._queue and not self._active:
                self._active = True
                threading.Thread(target=self._work, name="sparrow-nesting",
                                 daemon=True).start()

    def _pending_sigs(self) -> set[str]:
        sigs = {t.sig for t in self._queue}
        if self._current is not None:
            sigs.add(self._current.sig)
        return sigs

    def pending(self) -> set[str]:
        """The groups queued or under way."""
        with self._lock:
            return self._pending_sigs()

    def running(self) -> bool:
        with self._lock:
            return self._active

    def stopped(self) -> bool:
        """Stopped by its button (or "Tyhjennä kaikki")."""
        return self.cancel.is_set()

    def current(self) -> str | None:
        """The sig of the group being nested now."""
        with self._lock:
            return self._current.sig if self._current else None

    def status(self) -> tuple[str | None, int]:
        """``(label of the group under way, groups queued after it)``."""
        with self._lock:
            return (self._current.label if self._current else None), len(self._queue)

    def stop(self) -> None:
        self.cancel.set()

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until the queue is done (tests); False on timeout."""
        end = None if timeout is None else time.monotonic() + timeout
        while self.running():
            if end is not None and time.monotonic() > end:
                return False
            time.sleep(0.05)
        return True

    def _work(self) -> None:
        while True:
            with self._lock:
                if self.cancel.is_set():
                    self._queue.clear()
                if not self._queue:
                    self._current = None
                    self._active = False
                    return
                task = self._current = self._queue.popleft()
            self.progress.reset()
            try:
                entry = task.run(self.progress, self.cancel)
            except Cancelled:
                entry = None
            except Exception as exc:        # shown on the group; the next one goes on
                _log.exception("Nesting %s failed", task.label)
                self.errors[task.sig] = f"{type(exc).__name__}: {exc}"
                entry = None
            if entry is not None:
                self.cache[task.sig] = entry
            with self._lock:
                self._current = None
                self.done += 1


def job_for(cache: dict, *, adding: bool = False) -> NestingJob:
    """The session's nesting job, writing into ``cache``. A new one is made
    when there is none, when its results go elsewhere (the quote was
    emptied), or when groups are ``adding`` to a stopped one (which says it
    was stopped until then); a stopped job still ending ends on its own."""
    background: dict = st.session_state.setdefault(BACKGROUND, {})
    job = background.get("job")
    if job is None or job.cache is not cache or (adding and job.stopped()):
        job = background["job"] = NestingJob(cache)
    return job


def current_job() -> NestingJob | None:
    return st.session_state.get(BACKGROUND, {}).get("job")


def stop_background() -> None:
    """Stop the nesting, if any (``Tyhjennä kaikki``)."""
    job = current_job()
    if job is not None:
        job.stop()


def seen() -> int:
    """How many groups the job had finished when this page run started
    drawing the results: ``render_status`` draws the page again once more
    are done. Taken before the results are read."""
    job = current_job()
    return -1 if job is None else job.done


def render_status(seen_done: int | None = None, *, stop: bool = False) -> None:
    """Follows the nesting under way, if any, every second: the page is
    drawn again when a group finishes after ``seen_done`` (``seen()`` before
    the results were read; None: no results were drawn) and when the job
    ends. With ``stop`` (beside the calculate button on Nestaus only), it
    draws the stop button, and a stopped job says so until the next one;
    elsewhere it draws nothing."""
    job = current_job()
    if job is None:
        return
    if seen_done is None:
        seen_done = job.done
    if not job.running():
        if job.stopped() and stop:
            st.info("Levylaskenta keskeytettiin. Valmiiksi lasketut sijoittelut "
                    "muistetaan: **Laske levykäyttö** jatkaa niistä.")
        elif job.done != seen_done:
            st.rerun()      # it ended while this page was drawn
        return
    _status(job, seen_done, stop)


def render_group_bar(job: NestingJob, sig: str) -> None:
    """In a group's place on Nestaus: its progress bar while it is nested
    now, or that it waits its turn."""
    if job.current() == sig:
        _group_bar(job, sig)
    else:
        st.caption("Jonossa: lasketaan, kun edelliset ryhmät ovat valmiit.")


@st.fragment(run_every=1.0)
def _group_bar(job: NestingJob, sig: str) -> None:
    if job.current() != sig:
        return              # done: the page is drawn again with its result
    value, text = job.progress.snapshot()
    st.progress(value, text=f"Lasketaan — {text}")


def _stop(job: NestingJob) -> None:
    job.stop()


@st.fragment(run_every=1.0)
def _status(job: NestingJob, seen_done: int, stop: bool) -> None:
    if job.done != seen_done or not job.running():
        st.rerun(scope="app")       # draw the groups it finished
    # The progress bar is in the group's place (``render_group_bar``).
    if not stop:
        return
    if job.stopped():
        st.caption("Keskeytetään…")
    else:
        st.button("Keskeytä laskenta", key=STOP_KEY, on_click=_stop, args=(job,),
                  help="Pysäyttää levylaskennan. Valmiiksi lasketut sijoittelut "
                       "muistetaan.")


class SparrowProgress:
    """Nesting progress, written by the Sparrow worker threads, read by the UI.

    The bar moves per sheet size; within a size it follows the placed parts.
    The per-sheet search (several Sparrow runs before the first sheet is
    settled) places nothing yet, so each run also eases the bar forward a
    little — it never sits still while Sparrow is working. Several sizes may
    be nested at once: the bar counts the finished ones and the ones under way.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._start = time.monotonic()
            self._runs = 0
            self._size_count = 1
            self._done: set[int] = set()
            self._active: dict[int, str] = {}       # index: "w×h", sizes under way
            self._since: dict[int, int] = {}        # index: runs when it started
            self._placed: dict[tuple, tuple[int, int]] = {}
            self._mixing = False                    # every size done: planning across sizes

    def run_started(self) -> None:
        with self._lock:
            self._runs += 1

    def event(self, kind: str, **kw) -> None:
        with self._lock:
            if kind == "size":
                self._size_count = kw["count"]
                self._active[kw["index"]] = f"{kw['w']}×{kw['h']}"
                self._since[kw["index"]] = self._runs
            elif kind == "size_done":
                self._done.add(kw["index"])
                self._active.pop(kw["index"], None)
                self._placed.pop((max(kw["w"], kw["h"]), min(kw["w"], kw["h"])), None)
            elif kind == "mix":
                self._mixing = True
            elif kind == "sheet":
                self._placed[(kw["w"], kw["h"])] = (kw["placed"], kw["total"])

    def snapshot(self) -> tuple[float, str]:
        """``(bar value 0–1, status text)``."""
        with self._lock:
            # Runs are shared by the sizes under way: each gets its share.
            n_active = max(1, len(self._active))
            within = 0.0
            for index in self._active:
                runs = (self._runs - self._since.get(index, 0)) / n_active
                within += min(0.9, 1 - 0.85 ** runs)
            done = sum(p / t for p, t in self._placed.values() if t)
            within = max(within, min(done, len(self._active)))
            value = min(0.99, (len(self._done) + within) / self._size_count)
            sizes = ", ".join(self._active[i] for i in sorted(self._active)) or "—"
            text = (f"levykoko {sizes} ({len(self._done)}/{self._size_count} valmis)"
                    f" · yritys {self._runs}")
            if self._mixing:
                text = "levykoot valmiit · lasketaan levykokojen yhdistelmää"
            elif self._placed:
                placed = min(p for p, _ in self._placed.values())
                total = next(iter(self._placed.values()))[1]
                text += f" · sijoitettu {placed}/{total} kpl"
            text += f" · {time.monotonic() - self._start:.0f} s"
        return value, text
