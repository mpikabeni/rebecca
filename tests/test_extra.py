import pytest
from app.utils import allowed_url, parse_release, parse_slot

def test_slot():
    assert parse_slot("Lundi 8:05 3") == (0, "08:05", 3)
    with pytest.raises(ValueError):
        parse_slot("lundi 25:00 1")

def test_release():
    assert parse_release("Titre S02E05 VOSTFR") == {"season": 2, "episode": 5, "language": "VOSTFR"}

def test_blocked():
    assert not allowed_url("https://nyaa.si/a", {"nyaa.si"})
