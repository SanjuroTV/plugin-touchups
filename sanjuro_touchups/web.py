"""Touch-ups on a video's edit page (the File card's `video_file` slot, saved through `changes`), what it provides
the core (`media_header`, `display_shape`), and its line on Plugins › Manage. Every read is by key."""

from sqlalchemy import select

from . import fixes
from .models import TouchupFix, TouchupHeader

FIELD = "touchups.shape"
VIDEO = "touchups.video"


# The File card


def file_part(ctx_, db, video, form=None):
    """The Picture shape control's values, or None for a video without a file."""
    if video.file is None:
        return None
    probe = video.file.probe or {}
    fingerprint = video.file.fingerprint
    saved = db.get(TouchupFix, (fingerprint, fixes.SHAPE))
    header = db.get(TouchupHeader, fingerprint)
    value = saved.value if saved is not None else ""
    if form is not None and FIELD in form:
        value = form.get(FIELD) or ""
    choices = fixes.choices(probe)
    failed = header.error if header is not None else None
    return {
        "shape": value,
        "saved": saved.value if saved is not None else "",
        "own": fixes.own_label(probe),
        "choices": choices,
        "why_not": fixes.why_not(probe) if saved is None else None,
        "failed": failed,
        "waiting": header is not None and header.state == "pending",
        "in_effect": fixes.in_effect(header, video.file),
        "field": FIELD,
        "video_field": VIDEO,
    }


def before_change(ctx_, db, videos):
    return None


def after_change(ctx_, db, videos, before, form):
    """Save the File card's Picture shape, for the video whose page it is (not the other copies that share its
    record: a fix belongs to a file)."""
    if form is None or FIELD not in form:
        return
    try:
        video_id = int(form.get(VIDEO, ""))
    except ValueError:
        return
    video = next((v for v in videos if v.id == video_id), None)
    if video is None or video.file is None:
        return
    value = form.get(FIELD) or None
    if value is not None and value not in fixes.SHAPES:
        return
    if value is not None and fixes.why_not(video.file.probe) is not None:
        return
    fixes.set_fix(db, video, fixes.SHAPE, value)


# What the core asks for


def media_header(ctx_, db, video):
    """The file's corrected header, when one is built: `plugin_host.media_header`. One read by primary key."""
    if video.file is None:
        return None
    row = db.get(TouchupHeader, video.file.fingerprint)
    if row is None or row.state != "ready":
        return None
    return {
        "path": str(fixes.header_path(row.fingerprint)),
        "start": row.start,
        "length": row.length,
        "size": row.size,
        "mtime": row.mtime,
        "tag": "t" + fixes.key(f"{row.fingerprint}:{row.fixes}:{row.built_at.isoformat()}")[:12],
    }


def display_shape(ctx_, db, videos):
    """`{video_id: (width, height)}` for the videos whose file is served at a corrected shape: their headers by
    fingerprint (the primary key), a chunk at a time. Only where the header is in use for that video's own file
    (`fixes.in_effect`), as `/media` sends it: a copy with the same fingerprint may not be."""
    by_print = {}
    for video in videos:
        if video.file is not None:
            by_print.setdefault(video.file.fingerprint, []).append(video)
    found = {}
    prints = list(by_print)
    for start in range(0, len(prints), 500):
        rows = db.scalars(
            select(TouchupHeader).where(TouchupHeader.fingerprint.in_(prints[start : start + 500]), TouchupHeader.state == "ready")
        )
        for row in rows:
            value = fixes.parse(row.fixes).get(fixes.SHAPE)
            for video in by_print[row.fingerprint]:
                if not fixes.in_effect(row, video.file):
                    continue
                size = fixes.display_size(video.file.probe, value)
                if size is not None:
                    found[video.id] = size
    return found


def status_line(ctx_, db):
    count = fixes.files_touched(db)
    if not count:
        return "No files touched up yet. Picture shape is on a video’s edit page, in its File card.", None
    return f"{count:,} file{'' if count == 1 else 's'} touched up.", None
