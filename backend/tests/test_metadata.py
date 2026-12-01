import json
import zipfile

from cinematic_director.metadata import interpret_metadata, read_metadata_entry
from tests.replay_factory import SAMPLE_METADATA, write_mcpr


def test_known_keys_are_kept_and_not_renamed():
    report = interpret_metadata(dict(SAMPLE_METADATA))
    assert report["summary"]["mcversion"] == "1.21.1"
    assert report["summary"]["duration"] == 9809
    assert report["summary"]["protocol"] == 767
    assert "durationMs" not in report["summary"]
    assert "mcVersion" not in report["summary"]
    assert report["warnings"] == []
    assert report["uninterpreted_keys"] == []


def test_missing_protocol_is_not_invented():
    payload = dict(SAMPLE_METADATA)
    del payload["protocol"]
    report = interpret_metadata(payload)
    assert "protocol" not in report["summary"]
    assert any("protocol" in warning for warning in report["warnings"])
    assert "767" not in " ".join(report["warnings"])


def test_old_format_does_not_apply_replaystudio_lookup_table():
    report = interpret_metadata({"fileFormatVersion": 9, "mcversion": "1.12.2"})
    assert "protocol" not in report["summary"]
    assert any("표를 적용하지 않습니다" in warning for warning in report["warnings"])


def test_unknown_key_is_listed_and_not_given_a_meaning():
    report = interpret_metadata({"mcversion": "1.21.1", "futureField": {"a": 1}})
    assert report["summary"] == {"mcversion": "1.21.1"}
    assert report["uninterpreted_keys"] == ["futureField"]


def test_bool_is_not_treated_as_a_number():
    report = interpret_metadata({"duration": True, "singleplayer": "yes"})
    assert "duration" not in report["summary"]
    assert "singleplayer" not in report["summary"]


def test_zip_without_metadata(tmp_path):
    path = write_mcpr(tmp_path / "plain.mcpr", include_metadata=False)
    with zipfile.ZipFile(path) as archive:
        report = read_metadata_entry(archive)
    assert report["metadata_present"] is False
    assert report["metadata"] is None
    assert report["metadata_error"] is None


def test_wrong_metadata_filename_is_not_read(tmp_path):
    path = write_mcpr(tmp_path / "case.mcpr", metadata_name="MetaData.json")
    with zipfile.ZipFile(path) as archive:
        report = read_metadata_entry(archive)
    assert report["metadata_present"] is False
    assert any("MetaData.json" in warning for warning in report["warnings"])


def test_invalid_json(tmp_path):
    path = write_mcpr(tmp_path / "bad.mcpr", raw_metadata=b"{not json")
    with zipfile.ZipFile(path) as archive:
        report = read_metadata_entry(archive)
    assert report["metadata_present"] is True
    assert report["metadata_error"]
    assert "JSON" in report["metadata_error"]
