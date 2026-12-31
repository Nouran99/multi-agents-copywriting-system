import pytest

from core import canva


@pytest.fixture(autouse=True)
def design_counter(tmp_path, monkeypatch):
    """Tests must never change the real monthly count."""
    path = tmp_path / "canva_designs.json"
    monkeypatch.setattr(canva, "COUNTER", path)
    return path
