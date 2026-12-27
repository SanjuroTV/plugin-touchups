"""Picture shape: the corrected header for files with and without `pasp`, with `moov` before and after the video data, the
video data left byte for byte; `/media` sending the file with it, and as it is with Original, when the file changed, or with the
plugin off; the File card's control and saving it; its part of a backup, the headers built again after a restore; and that
every read is keyed. `tests` is Sanjuro's own (README.md): what's here is only this plugin's."""

import json
import os
import shutil
import struct
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest
from sqlalchemy import select, text

from sanjuro.db import get_db, write_transaction
from sanjuro.library import display
from sanjuro.models import Video
from sanjuro.plugin_host import lifecycle
from sanjuro_touchups import backup, fixes, mp4, signals, worker
from sanjuro_touchups.models import TouchupFix, TouchupHeader
from tests.library_helpers import add_video
from tests.test_library_web import library, ref  # noqa: F401  (the fixture)

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def make_clip(path, *, front=False, fragmented=False, size="854x480"):
    """Six seconds of H.264 at `size` with square pixels (a 16:9 picture), with sound."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = ["-movflags", "+faststart"] if front else (["-movflags", "frag_keyframe+empty_moov"] if fragmented else [])
    subprocess.run(
        [shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", *flags, str(path)],
        check=True,
    )  # fmt: skip
    return path


def without_pasp(path):
    """Rewrite a clip without its `pasp` box, as many encoders leave it."""
    index = mp4.read_index(path)
    _trak, entry = mp4.video_track(index)
    entry.children = [c for c in entry.children if c.type != b"pasp"]
    splice(path, index, mp4.write(index), path)


def splice(source, index, moov, out):
    data = Path(source).read_bytes()
    Path(out).write_bytes(data[: index.start] + moov + data[index.start + index.length :])


def ffprobe(path):
    found = subprocess.run(
        [shutil.which("ffprobe"), "-v", "error", "-select_streams", "v", "-show_entries",
         "stream=width,height,sample_aspect_ratio,display_aspect_ratio", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return json.loads(found.stdout)["streams"][0]


def frames(path):
    """Each decoded frame's checksum: the same pictures, whatever the header says."""
    found = subprocess.run(
        [shutil.which("ffmpeg"), "-v", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"],
        capture_output=True, text=True, check=True,
    )
    return [line.rsplit(",", 1)[-1].strip() for line in found.stdout.splitlines() if not line.startswith("#")]


def corrected(path, shape=Fraction(4, 3)):
    index = mp4.read_index(path)
    mp4.set_shape(index, shape)
    return index, mp4.write(index)


# The header


@needs_ffmpeg
@pytest.mark.parametrize("front", [False, True], ids=["moov at the end", "moov first"])
@pytest.mark.parametrize("pasp", [True, False], ids=["with pasp", "without pasp"])
def test_the_header_says_4_3_and_the_video_is_untouched(tmp_path, front, pasp):
    clip = make_clip(tmp_path / "clip.mp4", front=front)
    if not pasp:
        without_pasp(clip)
    assert ffprobe(clip)["display_aspect_ratio"] == "427:240"
    index, moov = corrected(clip)
    assert (index.start + index.length < index.file_size) == front
    out = tmp_path / "out.mp4"
    splice(clip, index, moov, out)
    shown = ffprobe(out)
    assert (shown["width"], shown["height"], shown["sample_aspect_ratio"], shown["display_aspect_ratio"]) == (854, 480, "320:427", "4:3")
    assert frames(out) == frames(clip)
    # Every byte outside the index is the original's.
    data, before = out.read_bytes(), clip.read_bytes()
    assert data[: index.start] == before[: index.start]
    assert data[index.start + len(moov) :] == before[index.start + index.length :]
    # Apple's players read the track's display width.
    again = mp4.read_index(out)
    trak, entry = mp4.video_track(again)
    width, height = struct.unpack(">II", trak.find(b"tkhd").head[-8:])
    assert (width >> 16, height >> 16) == (640, 480)
    assert entry.find(b"pasp").head == struct.pack(">II", 320, 427)


def mdats_around_moov(clip, out):
    """Rewrite a clip whose index comes last with its index between two `mdat`s: the video data split at a chunk in
    the middle, the second half after the index, its chunk offsets moved to match."""
    data = clip.read_bytes()
    index = mp4.read_index(clip)
    assert index.start + index.length == len(data)
    at = 0
    while data[at + 4 : at + 8] != b"mdat":
        at += struct.unpack_from(">I", data, at)[0]
    offsets = []
    for trak in index.moov.children:
        if trak.type == b"trak":
            stco = trak.find(b"mdia").find(b"minf").find(b"stbl").find(b"stco")
            count = struct.unpack_from(">I", stco.head, 4)[0]
            offsets += struct.unpack_from(f">{count}I", stco.head, 8)
    split = sorted(offsets)[len(offsets) // 2]
    mp4.move_offsets(index.moov, split, index.length + 8)
    moov = index.moov.bytes()
    assert len(moov) == index.length
    first = bytearray(data[:split])
    struct.pack_into(">I", first, at, split - at)
    second = data[split : index.start]
    out.write_bytes(bytes(first) + moov + struct.pack(">I4s", len(second) + 8, b"mdat") + second)
    return out


@needs_ffmpeg
def test_an_index_between_two_mdats_keeps_its_offsets(tmp_path):
    clip = make_clip(tmp_path / "clip.mp4")
    without_pasp(clip)
    middle = mdats_around_moov(clip, tmp_path / "middle.mp4")
    assert frames(middle) == frames(clip)
    index, moov = corrected(middle)
    assert len(moov) != index.length and index.start + index.length < index.file_size
    out = tmp_path / "out.mp4"
    splice(middle, index, moov, out)
    assert ffprobe(out)["display_aspect_ratio"] == "4:3"
    assert frames(out) == frames(clip)


@needs_ffmpeg
def test_a_short_chunk_table_cant_be_corrected(tmp_path):
    clip = make_clip(tmp_path / "clip.mp4")
    without_pasp(clip)
    data = bytearray(clip.read_bytes())
    at = data.index(b"stco")
    struct.pack_into(">I", data, at + 8, 0xFFFFFF)  # far more offsets than the box holds
    clip.write_bytes(bytes(data))
    with pytest.raises(mp4.CantFix, match="cut short"):
        fixes.build("x", clip, {"shape": "4:3"})


@needs_ffmpeg
def test_the_stream_settings_say_it_too(tmp_path):
    clip = make_clip(tmp_path / "clip.mp4")
    _index, moov = corrected(clip)
    index = mp4.read_index(clip)
    _trak, entry = mp4.video_track(index)
    before = entry.find(b"avcC").head
    sps = before[8 : 8 + struct.unpack_from(">H", before, 6)[0]]
    assert mp4.sps_shape(sps)[2] == ("idc", 1)  # x264 writes 1:1 as a table value
    patched = mp4.patch_sps(sps, 320, 427)
    assert mp4.sps_shape(patched)[2] == (320, 427)
    # Its other settings stay: the same pictures decode (above), and patching again gives the same bytes.
    assert mp4.patch_sps(patched, 320, 427) == patched


def test_escaping_round_trips():
    for payload in (b"\x00\x00\x01\x00\x00\x00\x02\x80", b"\x00\x00\x03\x01", bytes(range(8))):
        assert mp4._unescape(mp4._escape(payload)) == payload
        assert b"\x00\x00\x00" not in mp4._escape(payload) and b"\x00\x00\x01" not in mp4._escape(payload)


def test_shapes():
    pixel, display_width = mp4.shape_values(854, 480, Fraction(4, 3))
    assert (pixel, display_width) == (Fraction(320, 427), 640)
    assert fixes.own_label({"width": 854, "height": 480, "sar": "1280:1281"}) == "16:9"
    assert fixes.own_label({"width": 720, "height": 480, "sar": "32:27"}) == "16:9"
    assert fixes.own_label({"width": 640, "height": 480}) == "4:3"
    assert fixes.own_label({"width": 1920, "height": 800}) == "2.40:1"
    assert fixes.choices({"width": 854, "height": 480}) == [("", "Original (16:9)"), ("4:3", "4:3")]
    assert fixes.choices({"width": 640, "height": 480}) == [("", "Original (4:3)"), ("16:9", "16:9")]
    assert fixes.choices({"width": 1920, "height": 800}) == [("", "Original (2.40:1)"), ("4:3", "4:3"), ("16:9", "16:9")]
    assert fixes.display_size({"height": 480}, "4:3") == (640, 480)
    assert fixes.why_not({"container": "mov,mp4,m4a,3gp,3g2,mj2", "video_codec": "h264"}) is None
    assert "WebM" in fixes.why_not({"container": "matroska,webm", "video_codec": "vp9"})
    assert "HEVC" in fixes.why_not({"container": "mov,mp4", "video_codec": "hevc"})


@needs_ffmpeg
def test_what_cant_be_corrected(tmp_path):
    with pytest.raises(mp4.CantFix, match="fragments"):
        mp4.read_index(make_clip(tmp_path / "frag.mp4", fragmented=True))
    plain = tmp_path / "plain.bin"
    plain.write_bytes(b"\x00" * 64)
    with pytest.raises(mp4.CantFix):
        mp4.read_index(plain)


# In the library


@pytest.fixture
def installed(library):  # noqa: F811
    with library.app_context():
        lifecycle.install("touchups")
    return library


def add_clip(app, name="Throne/throne.mp4", **kwargs):
    path = make_clip(Path(app.config["CONTENT_DIR"]) / name, **kwargs)
    stat = path.stat()
    with write_transaction() as w:
        video = add_video(w, name, "Throne")
        video.file.probe = {"container": "mov,mp4,m4a,3gp,3g2,mj2", "video_codec": "h264", "width": 854, "height": 480, "duration": 6.0}
        video.file.size, video.file.mtime = stat.st_size, stat.st_mtime
        return video.id, path


def save_shape(app, video_id, shape):
    page = ref(app, "video", video_id)
    with app.app_context():
        video = get_db().get(Video, video_id)
        data = {"title": video.title, "kind": video.kind, "year": "", "series": "", "season_no": "", "episode_no": "", "description": ""}
    data.update({"touchups.video": str(video_id), "touchups.shape": shape})
    return app.alice.post(f"/library/videos/{page}", data=data)


@needs_ffmpeg
def test_saving_4_3_serves_the_corrected_file(installed, tmp_path):
    app = installed
    with app.app_context():
        video_id, path = add_clip(app)
    page = ref(app, "video", video_id)
    edit = app.alice.get(f"/library/videos/{page}").data.decode()
    assert "Picture shape" in edit and "the file says 16:9" in edit and "Original (16:9)" in edit
    original = app.alice.get(f"/media/{page}")
    original_tag = original.headers["ETag"]
    assert save_shape(app, video_id, "4:3").status_code == 302
    with app.app_context():
        db = get_db()
        fingerprint = db.get(Video, video_id).file.fingerprint
        assert db.get(TouchupFix, (fingerprint, "shape")).value == "4:3"
        assert db.get(TouchupHeader, fingerprint).state == "ready"
        assert display.remake_marker(app.config["DATA_DIR"], video_id).is_file()
        assert display.shapes(db, [db.get(Video, video_id)]) == {video_id: (640, 480)}
        assert fixes.files_touched(db) == 1
    whole = b"".join(app.alice.get(f"/media/{page}", headers={"Range": f"bytes=0-{path.stat().st_size + 10}"}).response)
    served = tmp_path / "served.mp4"
    served.write_bytes(whole)
    assert ffprobe(served)["display_aspect_ratio"] == "4:3"
    assert frames(served) == frames(path)
    # A range across the corrected header is the corrected file's bytes there, and the ETag isn't the file's own.
    with app.app_context():
        header = get_db().get(TouchupHeader, fingerprint)
    start = max(0, header.start - 100)
    part = app.alice.get(f"/media/{page}", headers={"Range": f"bytes={start}-{start + 999}"})
    assert part.status_code == 206 and part.data == whole[start : start + 1000]
    assert part.headers["ETag"] != original_tag
    edit = app.alice.get(f"/library/videos/{page}").data.decode()
    assert "Players are told to show it at <b>4:3</b>" in edit and 'value="4:3" form="video-form" checked' in edit

    # Original: the file is sent exactly as it is, and nothing of the header is left.
    assert save_shape(app, video_id, "").status_code == 302
    with app.app_context():
        db = get_db()
        assert db.get(TouchupFix, (fingerprint, "shape")) is None and db.get(TouchupHeader, fingerprint) is None
        assert not fixes.header_path(fingerprint).exists() and fixes.files_touched(db) == 0
    back = app.alice.get(f"/media/{page}", headers={"Range": f"bytes=0-{path.stat().st_size - 1}"})
    assert b"".join(back.response) == path.read_bytes() and back.headers["ETag"] == original_tag


@needs_ffmpeg
def test_a_changed_file_or_the_plugin_off_sends_the_file_as_it_is(installed):
    app = installed
    with app.app_context():
        video_id, path = add_clip(app)
    page = ref(app, "video", video_id)
    save_shape(app, video_id, "4:3")
    assert len(b"".join(app.alice.get(f"/media/{page}").response)) > 0
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    sent = app.alice.get(f"/media/{page}", headers={"Range": f"bytes=0-{path.stat().st_size - 1}"})
    assert b"".join(sent.response) == path.read_bytes()
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime - 5))
    with app.app_context():
        lifecycle.disable("touchups")
    sent = app.alice.get(f"/media/{page}", headers={"Range": f"bytes=0-{path.stat().st_size - 1}"})
    assert b"".join(sent.response) == path.read_bytes()
    assert "Picture shape" not in app.alice.get(f"/library/videos/{page}").data.decode()


@needs_ffmpeg
def test_a_change_that_fails_keeps_the_correction_in_use(installed, monkeypatch):
    app = installed
    with app.app_context():
        video_id, path = add_clip(app)
    page = ref(app, "video", video_id)
    original_tag = app.alice.get(f"/media/{page}").headers["ETag"]
    save_shape(app, video_id, "4:3")
    with app.app_context():
        fingerprint = get_db().get(Video, video_id).file.fingerprint
        moov = fixes.header_path(fingerprint)
    before = moov.read_bytes()

    def fails(index, shape):
        raise mp4.CantFix("Not today.")

    monkeypatch.setattr(mp4, "set_shape", fails)
    assert save_shape(app, video_id, "16:9").status_code == 302
    with app.app_context():
        db = get_db()
        header = db.get(TouchupHeader, fingerprint)
        assert (header.state, header.fixes, header.error) == ("ready", "shape=4:3", "Not today.")
        assert db.get(TouchupFix, (fingerprint, "shape")).value == "4:3"
        assert display.shapes(db, [db.get(Video, video_id)]) == {video_id: (640, 480)}
    assert moov.read_bytes() == before
    assert not list(moov.parent.glob("*.part"))
    assert app.alice.get(f"/media/{page}").headers["ETag"] != original_tag
    edit = app.alice.get(f"/library/videos/{page}").data.decode()
    assert "The new shape couldn’t be made: Not today. Players are still told to show it at <b>4:3</b>." in edit


@needs_ffmpeg
def test_a_header_built_for_fixes_changed_meanwhile_isnt_used(installed, monkeypatch):
    app = installed
    with app.app_context():
        video_id, path = add_clip(app)
    save_shape(app, video_id, "4:3")
    with app.app_context():
        fingerprint = get_db().get(Video, video_id).file.fingerprint
        moov = fixes.header_path(fingerprint)
    before = moov.read_bytes()
    build = fixes.build

    def edited_meanwhile(*args):
        found = build(*args)
        with write_transaction() as w:
            w.get(TouchupFix, (fingerprint, "shape")).value = "16:9"
        return found

    monkeypatch.setattr(fixes, "build", edited_meanwhile)
    with app.app_context():
        assert fixes.rebuild(fingerprint, path) is False
        assert get_db().get(TouchupHeader, fingerprint).fixes == "shape=4:3"
    assert moov.read_bytes() == before
    assert not list(moov.parent.glob("*.part"))


@needs_ffmpeg
def test_a_copy_with_the_same_fingerprint_plays_and_shows_its_own_shape(installed):
    app = installed
    with app.app_context():
        video_id, path = add_clip(app)
        copy = Path(app.config["CONTENT_DIR"]) / "Copy/throne.mp4"
        copy.parent.mkdir(parents=True)
        shutil.copyfile(path, copy)
        os.utime(copy, (copy.stat().st_atime, copy.stat().st_mtime + 60))
        with write_transaction() as w:
            first = w.get(Video, video_id).file
            other = add_video(w, "Copy/throne.mp4", "Throne copy")
            other.file.fingerprint, other.file.probe = first.fingerprint, dict(first.probe)
            other.file.size, other.file.mtime = copy.stat().st_size, copy.stat().st_mtime
            copy_id = other.id
    save_shape(app, video_id, "4:3")
    with app.app_context():
        db = get_db()
        assert display.shapes(db, [db.get(Video, video_id), db.get(Video, copy_id)]) == {video_id: (640, 480)}
    sent = app.alice.get(f"/media/{ref(app, 'video', copy_id)}", headers={"Range": f"bytes=0-{copy.stat().st_size - 1}"})
    assert b"".join(sent.response) == copy.read_bytes()
    edit = app.alice.get(f"/library/videos/{ref(app, 'video', copy_id)}").data.decode()
    assert "not in effect yet" in edit


@needs_ffmpeg
def test_fixes_missed_while_off_are_built_when_it_is_turned_on(installed):
    app = installed
    with app.app_context():
        video_id, _path = add_clip(app)
    save_shape(app, video_id, "4:3")
    page = ref(app, "video", video_id)
    with app.app_context():
        fingerprint = get_db().get(Video, video_id).file.fingerprint
        # As the worker leaves it when no file had the fingerprint, or a scan while the plugin was off.
        with write_transaction() as w:
            w.query(TouchupHeader).delete()
    assert "Saved as <b>4:3</b>, but not in effect yet" in app.alice.get(f"/library/videos/{page}").data.decode()
    with app.app_context():
        from sanjuro.plugin_host import context

        with context("touchups").scope():
            worker.setup(app)
            assert worker.step(app) == 0  # the walk found it, and goes on
            worker.step(app)
        assert get_db().get(TouchupHeader, fingerprint).state == "ready"
    assert "Players are told to show it at <b>4:3</b>" in app.alice.get(f"/library/videos/{page}").data.decode()


def test_a_file_that_cant_be_corrected(installed):
    app = installed
    with app.app_context(), write_transaction() as w:
        video = add_video(w, "Throne/throne.webm", "Throne")
        video.file.probe = {"container": "matroska,webm", "video_codec": "vp9", "width": 854, "height": 480}
        video_id = video.id
    page = ref(app, "video", video_id)
    edit = app.alice.get(f"/library/videos/{page}").data.decode()
    assert "This one is WebM." in edit and "disabled" in edit
    save_shape(app, video_id, "4:3")
    with app.app_context():
        assert get_db().scalar(select(TouchupFix)) is None


def test_a_file_that_fails_says_why(installed):
    app = installed
    with app.app_context(), write_transaction() as w:
        video = add_video(w, "Throne/missing.mp4", "Throne")
        video.file.probe = {"container": "mov,mp4", "video_codec": "h264", "width": 854, "height": 480}
        video_id = video.id
    save_shape(app, video_id, "4:3")
    edit = app.alice.get(f"/library/videos/{ref(app, 'video', video_id)}").data.decode()
    assert "This file couldn’t be corrected: The file couldn’t be read." in edit
    with app.app_context():
        assert get_db().scalar(select(TouchupFix)) is None


# Backups and restores


class Out:
    def __init__(self):
        self.files = {}

    def json(self, name, data):
        self.files[name] = data


class Section:
    def __init__(self, files):
        self.files = files

    def json(self, name, default=None):
        return self.files.get(name, default)


@needs_ffmpeg
def test_a_restore_brings_the_fixes_back_and_the_headers_are_built_again(installed):
    app = installed
    with app.app_context():
        video_id, _path = add_clip(app)
    save_shape(app, video_id, "4:3")
    with app.app_context():
        with write_transaction() as w:
            fingerprint = w.get(Video, video_id).file.fingerprint
            out = Out()
            assert backup.export(w, out) == {"fixes": 1}
            assert out.files == {"fixes.json": {"fixes": [{"fingerprint": fingerprint, "kind": "shape", "value": "4:3"}]}}
            # As a restore leaves it: the fixes, no headers, no folder.
            w.query(TouchupFix).delete()
            w.query(TouchupHeader).delete()
            fixes.header_path(fingerprint).unlink()
            assert backup.replace(w, Section(out.files)) == {"fixes": 1}
            assert backup.replace(w, Section({"fixes.json": {"fixes": [{"fingerprint": "x", "kind": "shape", "value": "5:4"}]}})) == {"fixes": 0}
            signals.on_new_videos(w, [video_id])
            assert w.get(TouchupHeader, fingerprint).state == "pending"
        worker.step(app)
        db = get_db()
        assert db.get(TouchupHeader, fingerprint).state == "ready" and fixes.header_path(fingerprint).is_file()
        # Found again as it is: nothing to build.
        with write_transaction() as w:
            signals.on_new_videos(w, [video_id])
            assert w.get(TouchupHeader, fingerprint).state == "ready"


# Reads


def test_reads_are_keyed(installed):
    with installed.app_context():
        db = get_db()
        statements = {
            "a file's fixes": "SELECT * FROM touchup_fixes WHERE fingerprint = 'x'",
            "a fix": "SELECT * FROM touchup_fixes WHERE fingerprint = 'x' AND kind = 'shape'",
            "a header": "SELECT * FROM touchup_headers WHERE fingerprint = 'x'",
            "headers": "SELECT * FROM touchup_headers WHERE fingerprint IN ('x', 'y') AND state = 'ready'",
            "fixes of videos": "SELECT * FROM touchup_fixes WHERE fingerprint IN ('x', 'y')",
            "waiting": "SELECT fingerprint FROM touchup_headers WHERE state = 'pending' ORDER BY fingerprint LIMIT 20",
            "their files": "SELECT fingerprint, path FROM media_files WHERE fingerprint IN ('x', 'y')",
            "the catch-up's batch": "SELECT fingerprint FROM touchup_fixes WHERE fingerprint > 'x' ORDER BY fingerprint, kind LIMIT 200",
            "the catch-up's headers": "SELECT * FROM touchup_headers WHERE fingerprint IN ('x', 'y')",
            "the catch-up's files": "SELECT * FROM media_files WHERE fingerprint IN ('x', 'y')",
        }
        for name, sql in statements.items():
            steps = [row[3] for row in db.execute(text("EXPLAIN QUERY PLAN " + sql))]
            assert not any(s.startswith("SCAN") or "TEMP B-TREE" in s for s in steps), (name, steps)
        # The backup's walk (approved 2026-12-14): its primary key in order, never sorted.
        walk = "SELECT * FROM touchup_fixes WHERE fingerprint > 'a' OR (fingerprint = 'a' AND kind > 'b') ORDER BY fingerprint, kind LIMIT 1000"
        assert not any("TEMP B-TREE" in row[3] for row in db.execute(text("EXPLAIN QUERY PLAN " + walk)))
