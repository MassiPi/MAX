from datetime import datetime

import pytest

from maxcube.protocol import (
    decode_boost, decode_until, encode_boost, encode_until, percent_to_byte,
    byte_to_percent, temp_and_time,
)


def test_until_matches_protocol_doc():
    # Example of the community protocol documentation: 29 Aug 2011, 02:00
    assert encode_until(datetime(2011, 8, 29, 2, 0)) == "9D0B04"


def test_until_roundtrip():
    d = datetime(2027, 1, 31, 23, 30)
    assert decode_until(*bytes.fromhex(encode_until(d))) == d


def test_boost_roundtrip():
    assert decode_boost(encode_boost(60, 80)) == (60, 80)
    with pytest.raises(ValueError):
        encode_boost(7, 80)


def test_percent_no_drift():
    for v in range(101):
        assert byte_to_percent(percent_to_byte(v)) == v


def test_temp_and_time():
    assert temp_and_time(16, "06:05") == "4049"
