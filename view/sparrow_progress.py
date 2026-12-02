"""Progress bar for a long Sparrow run: the work runs in a worker thread that
feeds a ``SparrowProgress`` tracker; the script thread redraws the bar.

A run can be stopped with its **Keskeytä laskenta** button: its ``cancel``
event is set, and the nesting kills its Sparrow processes and ends
(``core.sparrow.Cancelled``). Any other click on the page doesn't wait for
the run: the page answers at once and the run goes on in the background
(``BACKGROUND``), shown above the results with the same stop button. Its
Sparrow runs are remembered, so when it ends the page is drawn again and the
groups it finished are planned from them without the calculate button."""

from __future__ import annotations

import itertools
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field

import streamlit as st

from core.sparrow import Cancelled

BACKGROUND = "dxf_sparrow_background"   # {"job": _Job}: the run going on in the background
STOP_KEY = "dxf_sparrow_stop"
_STOP_IDS = itertools.count()       # each group's run on a page gets its own button


@dataclass
class _Job:
    progress: "SparrowProgress"
    label: str
    cancel: threading.Event = field(default_factory=threading.Event)
    future: Future | None = None


def _stop(cancel: threading.Event) -> None:
    cancel.set()


def run_with_progress(progress: "SparrowProgress", label: str, fn, *args,
                      cancel: threading.Event | None = None, **kwargs):
    """Call ``fn(*args, on_progress=progress.event, **kwargs)`` behind a progress bar
    and a stop button that sets ``cancel`` (``fn`` must then raise
    ``Cancelled``; the page says the run was stopped).

    Returns ``fn``'s result (re-raising its exception); the bar is removed when
    it finishes. When the page is interrupted by another click, ``fn`` goes on
    in the background (``render_background``) and the click is answered at once.
    """
    progress.reset()
    job = _Job(progress, label, cancel or threading.Event())
    # Kept in the session from the start: when another click stops this page
    # run, the run goes on in the background (``render_background``). Taken
    # now, because once the page run is stopped, Streamlit calls (the
    # session state's too) raise.
    background: dict = st.session_state.setdefault(BACKGROUND, {})
    background["job"] = job
    st.button("Keskeytä laskenta", key=f"{STOP_KEY}_{next(_STOP_IDS)}", on_click=_stop,
              args=(job.cancel,),
              help="Pysäyttää levylaskennan. Valmiiksi lasketut sijoittelut muistetaan.")
    bar = st.progress(0.0, text=f"Lasketaan: {label}…")
    pool = ThreadPoolExecutor(max_workers=1)
    job.future = pool.submit(fn, *args, on_progress=progress.event, **kwargs)
    pool.shutdown(wait=False)
    while not wait([job.future], timeout=0.5).done:
        value, text = progress.snapshot()
        bar.progress(value, text=f"{label} — {text}")
    try:
        result = job.future.result()
    except Cancelled:
        st.rerun()                              # the note says it was stopped
    if background.get("job") is job:
        background.pop("job")
    bar.empty()
    return result


def background_running() -> bool:
    """Is a run going on in the background?"""
    job = st.session_state.get(BACKGROUND, {}).get("job")
    return job is not None and job.future is not None and not job.future.done()


def stop_background() -> None:
    """Stop the run going on in the background, if any (``Tyhjennä kaikki``)."""
    job = st.session_state.get(BACKGROUND, {}).get("job")
    if job is not None:
        job.cancel.set()


def render_background() -> None:
    """The background run, if there is one: its progress and stop button,
    redrawn every second; the page is drawn again when it ends. A run that
    was stopped says so until the next one starts."""
    background = st.session_state.get(BACKGROUND, {})
    job = background.get("job")
    if job is None or job.future is None:
        return
    if job.future.done():
        if job.cancel.is_set() or isinstance(job.future.exception(), Cancelled):
            # Said until the next nesting starts.
            st.info(f"Levylaskenta keskeytettiin ({job.label}). Valmiiksi lasketut "
                    "sijoittelut muistetaan: **Laske levykäyttö** jatkaa niistä.")
        else:
            background.pop("job", None)
        return
    _background_status(job)


@st.fragment(run_every=1.0)
def _background_status(job: _Job) -> None:
    if job.future.done():
        st.rerun(scope="app")       # draw the results it finished
    value, text = job.progress.snapshot()
    c1, c2 = st.columns([4, 1], vertical_alignment="center")
    c1.progress(value, text=f"Taustalla: {job.label} — {text}")
    if job.cancel.is_set():
        c2.caption("Keskeytetään…")
    else:
        c2.button("Keskeytä laskenta", key=f"{STOP_KEY}_bg", on_click=_stop,
                  args=(job.cancel,))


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
