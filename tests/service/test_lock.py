from pathlib import Path

import json

from jarvis.service.lock import INFO_FILE, ServiceLock, read_service_info, service_running


def test_only_one_service_per_home(tmp_path: Path) -> None:
    first, second = ServiceLock(tmp_path), ServiceLock(tmp_path)
    assert first.acquire("127.0.0.1", 8000)
    info = read_service_info(tmp_path)
    assert info["host"] == "127.0.0.1" and info["port"] == 8000 and info["pid"] > 0
    assert set(info) == {"pid", "host", "port"}  # nothing secret in it
    assert not second.acquire("127.0.0.1", 8001)
    first.release()
    assert read_service_info(tmp_path) is None
    assert second.acquire("127.0.0.1", 8001)
    second.release()


def test_info_left_by_a_killed_service_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "service.lock").write_text("", encoding="utf-8")
    (tmp_path / INFO_FILE).write_text(json.dumps({"pid": 1, "host": "127.0.0.1", "port": 9}), encoding="utf-8")
    assert not service_running(tmp_path)
    assert read_service_info(tmp_path) is None  # nobody holds the lock
    with ServiceLock(tmp_path) as lock:
        assert lock.acquire("127.0.0.1", 8000)
        assert service_running(tmp_path)
        assert read_service_info(tmp_path)["port"] == 8000  # overwritten by the live service
