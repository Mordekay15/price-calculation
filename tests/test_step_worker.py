"""STEP models read in a worker process (``core.step_worker``): the same
result as in the page's own process, and a model that hangs or crashes the
worker becomes a problem on its card, not a stopped page."""

import pytest

from core import step_worker
from core.step_worker import StepJobError


def test_a_hung_job_is_killed_at_its_time_limit():
    with pytest.raises(StepJobError, match="yli 2 s"):
        step_worker._run({"kind": "sleep", "seconds": 60}, timeout=2)


def test_a_crashed_worker_is_an_error_not_a_crash():
    with pytest.raises(StepJobError) as exc:
        step_worker._run({"kind": "crash"}, timeout=30)
    assert str(exc.value) == step_worker.CRASHED


def test_a_model_that_times_out_comes_back_with_its_problem(monkeypatch):
    def hang(job, timeout):
        raise StepJobError(step_worker.timed_out(timeout))

    monkeypatch.setattr(step_worker, "_run", hang)
    res = step_worker.read_step_file(b"ISO-10303-21;", "m", "runko.step", timeout=5)
    model, flats = res.record
    assert not res.shapes and flats == {}
    assert model.problems == res.problems == [step_worker.timed_out(5)]


def test_a_model_reads_the_same_as_in_the_page_process():
    pytest.importorskip("OCP")
    from core.readers import read_step_file
    from tests.step_models import assembly_step

    data = assembly_step()
    here = read_step_file(data, "m", "runko.step")
    there = step_worker.read_step_file(data, "m", "runko.step")
    assert all(p.shape is None for p in there.record[0].parts)
    assert [p.key for p in there.record[0].parts] == [p.key for p in here.record[0].parts]
    assert [(s.origin, len(s.outline)) for s in there.shapes] == \
        [(s.origin, len(s.outline)) for s in here.shapes]
    assert there.facts == here.facts


def test_a_bodys_3d_view_is_made_in_the_worker():
    pytest.importorskip("OCP")
    from core.step import read_step
    from tests.step_models import assembly_step

    data = assembly_step()
    key = read_step(data, "runko.step").parts[0].key
    verts, tris, lines = step_worker.mesh(data, "runko.step", key)
    assert verts and tris and lines
