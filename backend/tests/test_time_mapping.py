from cinematic_director.errors import UserFacingError
from cinematic_director.time_mapping import (
    FORMULA,
    default_mapping,
    mapping_from_request,
    replay_time_ms,
    video_time_ms,
)
import pytest


def test_default_mapping_is_offset_zero_and_speed_one():
    mapping = default_mapping()
    assert mapping["offsetMs"] == 0
    assert mapping["speed"] == 1
    assert mapping["method"] == "default"
    assert mapping["notReplayModFormat"] is True
    assert mapping["formula"] == FORMULA
    assert replay_time_ms(32500, mapping["offsetMs"], mapping["speed"]) == 32500
    assert video_time_ms(32500, mapping["offsetMs"], mapping["speed"]) == 32500


def test_one_point_sets_offset_and_keeps_speed_one():
    mapping = mapping_from_request(
        offset_ms=None,
        speed=None,
        points=[{"video_ms": 1000, "replay_ms": 2500}],
        reset=False,
        replay_id=None,
    )
    assert mapping["method"] == "offset"
    assert mapping["speed"] == 1
    assert mapping["offsetMs"] == 1500
    assert replay_time_ms(0, mapping["offsetMs"], mapping["speed"]) == 1500
    assert video_time_ms(2500, mapping["offsetMs"], mapping["speed"]) == 1000


def test_two_points_set_speed_and_offset():
    mapping = mapping_from_request(
        offset_ms=None,
        speed=None,
        points=[
            {"videoMs": 0, "replayMs": 1000},
            {"videoMs": 2000, "replayMs": 5000},
        ],
        reset=False,
        replay_id="replay",
    )
    assert mapping["method"] == "two_point"
    assert mapping["speed"] == 2
    assert mapping["offsetMs"] == 1000
    assert mapping["replayId"] == "replay"
    assert replay_time_ms(1000, mapping["offsetMs"], mapping["speed"]) == 3000
    assert video_time_ms(5000, mapping["offsetMs"], mapping["speed"]) == 2000


def test_manual_offset_can_be_negative():
    mapping = mapping_from_request(
        offset_ms=-500,
        speed=1,
        points=[],
        reset=False,
        replay_id=None,
    )
    assert mapping["method"] == "manual"
    assert replay_time_ms(500, mapping["offsetMs"], mapping["speed"]) == 0
    assert replay_time_ms(0, mapping["offsetMs"], mapping["speed"]) == -500


def test_reset_returns_the_default():
    mapping = mapping_from_request(
        offset_ms=10,
        speed=2,
        points=[],
        reset=True,
        replay_id=None,
    )
    assert mapping["method"] == "default"
    assert mapping["offsetMs"] == 0
    assert mapping["speed"] == 1


def test_same_video_time_is_rejected():
    with pytest.raises(UserFacingError, match="같습니다"):
        mapping_from_request(
            offset_ms=None,
            speed=None,
            points=[{"video_ms": 1000, "replay_ms": 0}, {"video_ms": 1000, "replay_ms": 2000}],
            reset=False,
            replay_id=None,
        )


def test_backwards_points_are_rejected():
    with pytest.raises(UserFacingError, match="거꾸로"):
        mapping_from_request(
            offset_ms=None,
            speed=None,
            points=[{"video_ms": 0, "replay_ms": 5000}, {"video_ms": 2000, "replay_ms": 1000}],
            reset=False,
            replay_id=None,
        )


def test_zero_speed_cannot_invert():
    with pytest.raises(UserFacingError):
        video_time_ms(1000, 0, 0)
