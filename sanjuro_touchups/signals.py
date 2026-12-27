"""What Touch-ups does on the core's events, inside the write of what happened (only while it's on).

`videos.added`: a scan made videos or found their files changed, or a restore brought the library back. A file
with fixes whose header isn't built for it as it is now waits for the service (`worker`). Reads: the videos by
primary key `IN (...)`, and their fixes and headers by fingerprint (the primary keys), a chunk at a time.
"""

import os

from sqlalchemy import select

from sanjuro.plugin_api.models import Video
from . import ctx, fixes
from .models import TouchupFix, TouchupHeader

CHUNK = 500


def on_new_videos(db, video_ids, data_dir=None):
    ids = list(video_ids)
    waiting = False
    for start in range(0, len(ids), CHUNK):
        videos = list(db.scalars(select(Video).where(Video.id.in_(ids[start : start + CHUNK]))))
        files = {v.file.fingerprint: v.file for v in videos if v.file is not None}
        if not files:
            continue
        prints = list(files)
        with_fixes = {}
        for fix in db.scalars(select(TouchupFix).where(TouchupFix.fingerprint.in_(prints))):
            with_fixes.setdefault(fix.fingerprint, {})[fix.kind] = fix.value
        headers = {h.fingerprint: h for h in db.scalars(select(TouchupHeader).where(TouchupHeader.fingerprint.in_(list(with_fixes))))}
        for fingerprint, found in with_fixes.items():
            if _current(headers.get(fingerprint), files[fingerprint], found):
                continue
            fixes.store(db, fingerprint, found, pending=True)
            waiting = True
    if waiting:
        ctx().wake("headers")


def _current(header, file, found):
    """Whether a header is built for the file as it is now, with these fixes."""
    if header is None or header.state != "ready" or header.fixes != fixes.describe(found):
        return False
    try:
        stat = os.stat(ctx().media / file.path)
    except OSError:
        return False
    return stat.st_size == header.size and abs(stat.st_mtime - (header.mtime or 0)) <= 1e-3 and fixes.header_path(header.fingerprint).is_file()
