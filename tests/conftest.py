"""Shared helpers: build small DXF drawings in memory with ezdxf."""

import io

import ezdxf
import pytest


def rect(msp, x, y, w, h, **attribs):
    msp.add_lwpolyline([(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                       close=True, dxfattribs=attribs)


def dxf_bytes(doc) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


@pytest.fixture
def drawing():
    """``drawing(units=4)`` → ``(doc, msp)``; ``units=0`` leaves the unit out."""
    def make(units: int = 4):
        doc = ezdxf.new(setup=True)
        doc.header["$INSUNITS"] = units
        return doc, doc.modelspace()
    return make


@pytest.fixture(autouse=True)
def _plan_in_this_process(monkeypatch):
    """Plans run here, not in a process of their own (``best_plan``): a fresh
    process per plan would slow every test. test_cutting_stock checks the
    process on its own."""
    import core.cutting_stock as cs
    monkeypatch.setattr(cs, "_IN_PROCESS", False)
