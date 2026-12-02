"""The nesting job (``view.sparrow_progress.NestingJob``): groups nested one
after another in a worker thread, so the page never waits for Sparrow."""

import threading

from core.sparrow import Cancelled
from view.sparrow_progress import NestingJob, Task


def _task(sig, gate=None, out=None, log=None):
    def run(progress, cancel):
        if log is not None:
            log.append(sig)
        if gate is not None:
            while not gate.wait(0.01):
                if cancel.is_set():
                    raise Cancelled
        return {"result": out or sig}
    return Task(sig, f"group {sig}", run)


def test_groups_are_nested_in_turn_into_the_cache():
    cache, log = {}, []
    job = NestingJob(cache)
    job.add([_task("a", log=log), _task("b", log=log)])
    assert job.wait(5)
    assert cache == {"a": {"result": "a"}, "b": {"result": "b"}}
    assert log == ["a", "b"] and job.done == 2 and not job.pending()


def test_a_group_already_queued_or_running_is_not_queued_twice():
    cache, log, gate = {}, [], threading.Event()
    job = NestingJob(cache)
    job.add([_task("a", gate, log=log), _task("b", log=log)])
    job.add([_task("a", log=log), _task("b", log=log), _task("c", log=log)])
    assert job.pending() == {"a", "b", "c"}
    while job.status()[0] is None:
        threading.Event().wait(0.01)
    assert job.status() == ("group a", 2)
    gate.set()
    assert job.wait(5)
    assert log == ["a", "b", "c"]


def test_groups_added_after_the_job_ended_start_it_again():
    cache = {}
    job = NestingJob(cache)
    job.add([_task("a")])
    assert job.wait(5)
    job.add([_task("b")])
    assert job.wait(5)
    assert set(cache) == {"a", "b"}


def test_stop_drops_the_queued_groups_and_keeps_the_finished():
    cache, gate = {}, threading.Event()
    job = NestingJob(cache)
    job.add([_task("a"), _task("b", gate), _task("c")])
    while job.status()[0] != "group b":
        threading.Event().wait(0.01)
    job.stop()
    assert job.wait(5)
    assert set(cache) == {"a"} and job.stopped() and not job.pending()


def test_a_failed_group_says_why_and_the_next_goes_on():
    def broken(progress, cancel):
        raise ValueError("bad shape")

    cache = {}
    job = NestingJob(cache)
    job.add([Task("a", "group a", broken), _task("b")])
    assert job.wait(5)
    assert job.errors == {"a": "ValueError: bad shape"} and set(cache) == {"b"}
