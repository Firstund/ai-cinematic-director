"""Write a new .mcpr whose only change is timelines.json.

The copy steps follow replay-cinematic-director ``write_timeline_copy``:
read the source, write a temp zip, check every other entry's CRC, then publish
the new name. The source path is opened with ``rb`` only, through zipfile.
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable

from cinematic_director.analysis_camera import dumps_timelines, validate_timelines
from cinematic_director.errors import UserFacingError
from cinematic_director.replay_files import sha256_file

TIMELINES = "timelines.json"
REQUIRED = ("metaData.json", "recording.tmcpr")


def read_duration_ms(source: Path) -> int:
    with zipfile.ZipFile(source) as archive:
        try:
            meta = json.loads(archive.read("metaData.json").decode("utf-8"))
        except (KeyError, UnicodeError, json.JSONDecodeError) as exc:
            raise UserFacingError("복사본의 metaData.json 을 읽지 못했습니다.") from exc
    duration = meta.get("duration")
    if not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0:
        raise UserFacingError("리플레이 길이(duration)가 없습니다. 길이를 추측하지 않습니다.")
    return duration


def write_analysis_mcpr(
    source: Path,
    dest: Path,
    timeline_root: dict[str, Any],
    *,
    on_progress: Callable[[int, int], None] | None = None,
) -> None:
    """Write ``dest``. ``source`` is not modified. ``timeline_root`` may be only the ``""`` timeline."""
    if source.resolve() == dest.resolve():
        raise UserFacingError("분석용 리플레이를 원본 복사본 자리에 쓰지 않습니다.")
    errors = validate_timelines(timeline_root if "" in timeline_root else {"": timeline_root[""]})
    if errors:
        raise UserFacingError("카메라 경로 형식이 ReplayMod 검사와 다릅니다. 파일을 만들지 않았습니다.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(dest.name + ".writing.tmp")
    if temporary.exists():
        temporary.unlink()
    before = sha256_file(source)
    try:
        with zipfile.ZipFile(source) as incoming:
            names = incoming.namelist()
            for required in REQUIRED:
                if required not in names:
                    raise UserFacingError(f"복사본 안에 {required} 이 없습니다. 분석용 파일을 만들지 않았습니다.")
            if len(set(names)) != len(names):
                raise UserFacingError("복사본 안에 같은 이름의 항목이 여러 개 있습니다.")
            old: dict[str, Any] = {}
            if TIMELINES in names:
                try:
                    old = json.loads(incoming.read(TIMELINES).decode("utf-8"))
                except (UnicodeError, json.JSONDecodeError) as exc:
                    raise UserFacingError("복사본의 timelines.json 을 읽지 못했습니다.") from exc
                if not isinstance(old, dict):
                    raise UserFacingError("복사본의 timelines.json 모양이 예상과 다릅니다.")
            merged = dict(old)
            merged[""] = timeline_root[""]
            merged_errors = validate_timelines(merged)
            if merged_errors:
                raise UserFacingError("합친 카메라 경로가 ReplayMod 형식 검사를 통과하지 못했습니다.")
            payload = dumps_timelines(merged)
            source_crc = {info.filename: (info.CRC, info.file_size) for info in incoming.infolist()}
            total = sum(info.file_size for info in incoming.infolist()) or 1
            written = 0
            with zipfile.ZipFile(temporary, "w") as outgoing:
                for info in incoming.infolist():
                    new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    new_info.compress_type = info.compress_type
                    new_info.external_attr = info.external_attr
                    new_info.create_system = info.create_system
                    if info.filename == TIMELINES:
                        outgoing.writestr(new_info, payload)
                    else:
                        with incoming.open(info) as src, outgoing.open(new_info, "w") as dst:
                            shutil.copyfileobj(src, dst, 1024 * 1024)
                    written += info.file_size
                    if on_progress:
                        on_progress(min(written, total), total)
                if TIMELINES not in names:
                    new_info = zipfile.ZipInfo(TIMELINES, date_time=incoming.infolist()[-1].date_time)
                    new_info.compress_type = zipfile.ZIP_DEFLATED
                    outgoing.writestr(new_info, payload)
        _verify(temporary, source_crc, names)
        temporary.replace(dest)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        after = sha256_file(source)
        if after != before:
            raise UserFacingError("원본 복사본의 해시가 작업 중에 바뀌었습니다. 분석용 파일을 쓰지 않습니다.")


def _verify(path: Path, source_crc: dict[str, tuple[int, int]], source_names: list[str]) -> None:
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad is not None:
            raise UserFacingError(f"만든 리플레이 검사에 실패했습니다: {bad}")
        expect = list(source_names) + ([TIMELINES] if TIMELINES not in source_names else [])
        if archive.namelist() != expect:
            raise UserFacingError("만든 리플레이의 항목 목록이 복사본과 다릅니다.")
        for info in archive.infolist():
            if info.filename == TIMELINES:
                continue
            if (info.CRC, info.file_size) != source_crc[info.filename]:
                raise UserFacingError(f"만든 리플레이의 {info.filename} 이 복사본과 다릅니다.")
        document = json.loads(archive.read(TIMELINES).decode("utf-8"))
        errors = validate_timelines(document)
        if errors:
            raise UserFacingError("만든 timelines.json 이 ReplayMod 형식과 다릅니다.")
