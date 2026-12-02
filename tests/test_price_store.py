import dataclasses
import os

from core import suppliers


def test_save_then_load_and_reload_after_a_new_save(tmp_path):
    supplier = dataclasses.replace(suppliers.SUPPLIERS[0], path=tmp_path / "prices.json")
    assert suppliers.load(supplier) is None

    suppliers.save(supplier, {"thin": [{"Paksuus (mm)": "2", "S235 | 1000x2000": 900.0}]}, "a.pdf")
    first = suppliers.load(supplier)
    assert first["source_file"] == "a.pdf"
    assert suppliers.load(supplier) is first           # cached until the file changes

    suppliers.save(supplier, {"thin": [{"Paksuus (mm)": "2", "S235 | 1000x2000": 950.0}]}, "b.pdf")
    stat = supplier.path.stat()
    os.utime(supplier.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    second = suppliers.load(supplier)
    assert second["source_file"] == "b.pdf"
    assert second["data"]["thin"][0]["S235 | 1000x2000"] == 950.0


def test_monitor_stock_by_size(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)            # the Monitor file's path is relative
    assert suppliers.monitor_stock("DC01 AmO", "1") == {}
    suppliers.save(suppliers.by_key("monitor"), {"Monitor": []}, "v.csv",
                   {"stock": {"DC01 AmO | 1 | 1250x2500": 12.5, "DC01 AmO | 2 | 1250x2500": 3.0}})
    # Whole sheets only: Monitor's 12.5 kpl is 12 sheets and part of one.
    assert suppliers.monitor_stock("DC01 AmO", "1") == {(1250, 2500): 12}
