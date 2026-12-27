"""A file's fixes and the header built from them: what can be fixed, building the header into the plugin's folder,
and saving or removing a fix. Reads are by key: fixes and headers by fingerprint (their primary keys).

A file's header is built from all its fixes at once (today only `shape`), so a later fix is a new kind here and a
step in `build`.
"""

import hashlib
import os
import secrets
import struct
from fractions import Fraction

from sqlalchemy import delete, select

from sanjuro.plugin_api import library
from sanjuro.plugin_api.models import utcnow
from . import ctx, mp4
from .models import TouchupFix, TouchupHeader

SHAPE = "shape"
# The shapes Picture shape offers (maintainer, 2026-12-14), and how close a file's own must be to count as one.
SHAPES = {"4:3": Fraction(4, 3), "16:9": Fraction(16, 9)}
CLOSE = 0.03
CONTAINERS = {"mov", "mp4"}
FILES = "files"


def key(fingerprint):
    """A file name for a fingerprint, whatever characters it has."""
    return hashlib.sha256(fingerprint.encode()).hexdigest()[:40]


def header_path(fingerprint):
    return ctx().files / f"{key(fingerprint)}.moov"


def describe(fixes):
    """`{kind: value}` as one string (`"shape=4:3"`), which a header row keeps to say what it was built from."""
    return ";".join(f"{kind}={value}" for kind, value in sorted(fixes.items()))


def parse(text):
    return dict(part.split("=", 1) for part in (text or "").split(";") if "=" in part)


# Picture shape


def own_label(probe):
    """The shape the file says, as a person reads it ("16:9", "4:3", "2.39:1"), or None."""
    shape = library.picture_shape(probe)
    if shape is None:
        return None
    for label, value in SHAPES.items():
        if abs(shape / float(value) - 1) <= CLOSE:
            return label
    return f"{shape:.2f}:1"


def choices(probe):
    """What the choice offers: `[(value, label)]`, Original (with the file's own shape) first, then each shape the
    file isn't already."""
    own = own_label(probe)
    found = [("", f"Original ({own})" if own else "Original")]
    return found + [(value, value) for value in SHAPES if value != own]


def why_not(probe):
    """Why this file can't be corrected, to a person, or None when it may be (`mp4` has the last word)."""
    probe = probe if isinstance(probe, dict) else {}
    names = set(str(probe.get("container") or "").split(","))
    if not names & CONTAINERS:
        kind = "WebM" if "webm" in names else (str(probe.get("container") or "unknown").split(",")[0].upper())
        return f"Only MP4 and MOV files with H.264 can be corrected. This one is {kind}."
    if probe.get("video_codec") != "h264":
        codec = str(probe.get("video_codec") or "unknown").upper()
        return f"Only MP4 and MOV files with H.264 can be corrected. This one’s video is {codec}."
    return None


def display_size(probe, value):
    """`(width, height)` a picture is shown at with the shape `value`, from its probe's height."""
    shape = SHAPES.get(value)
    try:
        height = int((probe or {}).get("height"))
    except (TypeError, ValueError):
        return None
    if shape is None or height <= 0:
        return None
    return int(round(height * shape)), height


# Building


def build(fingerprint, path, fixes):
    """Build the header for the file at `path` with `fixes`, beside the one in use: `(values, part)`, the header
    row's values (`start`, `length`, `size`, `mtime`) and the new header's file, which `place` puts in use once its
    row is stored (`discard` when it isn't). Raises mp4.CantFix (or OSError) when it can't."""
    stat = os.stat(path)
    try:
        index = mp4.read_index(path)
        if SHAPE in fixes:
            mp4.set_shape(index, SHAPES[fixes[SHAPE]])
        data = mp4.write(index)
    except (struct.error, ValueError, IndexError) as problem:
        raise mp4.CantFix("The file’s index couldn’t be read.") from problem
    if os.stat(path).st_mtime != stat.st_mtime:
        raise mp4.CantFix("The file changed while it was being read.")
    target = header_path(fingerprint)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f"{target.name}.{secrets.token_hex(6)}.part")
    part.write_bytes(data)
    return {"start": index.start, "length": index.length, "size": stat.st_size, "mtime": stat.st_mtime}, part


def place(fingerprint, part):
    """Put a header `build` made in use, in place of the one before."""
    os.replace(part, header_path(fingerprint))


def discard(part):
    if part is not None:
        part.unlink(missing_ok=True)


def why(problem):
    return str(problem) if isinstance(problem, mp4.CantFix) else "The file couldn’t be read."


def store(db, fingerprint, fixes, built=None, pending=False):
    """Record what was built (or that it waits) for a file's `fixes`."""
    row = db.get(TouchupHeader, fingerprint) or TouchupHeader(fingerprint=fingerprint)
    row.fixes = describe(fixes)
    row.state = "pending" if pending else "ready"
    row.error = None
    row.start, row.length, row.size, row.mtime = (
        (built["start"], built["length"], built["size"], built["mtime"]) if built else (None, None, None, None)
    )
    row.built_at = utcnow() if built else None
    db.add(row)
    return row


def store_error(db, fingerprint, fixes, error):
    """Record why a file's `fixes` couldn't be built. A header in use stays in use, as it was built, with the error
    beside it; otherwise the row says `failed`."""
    row = db.get(TouchupHeader, fingerprint)
    if row is not None and row.state == "ready":
        row.error = error
        return row
    row = row or TouchupHeader(fingerprint=fingerprint)
    row.fixes, row.state, row.error = describe(fixes), "failed", error
    row.start = row.length = row.size = row.mtime = row.built_at = None
    db.add(row)
    return row


def in_effect(header, file):
    """Whether `header` is in use for `file` (a `MediaFile`): built, and for the file as the scan last saw it. A copy
    elsewhere with the same fingerprint, or a file changed since, plays as it is (`/media` checks the same)."""
    if header is None or header.state != "ready" or file is None or header.size is None:
        return False
    return file.size == header.size and abs((file.mtime or 0) - (header.mtime or 0)) <= 1e-3


def fixes_of(db, fingerprint):
    """`{kind: value}` of a file's fixes: a range of the primary key."""
    return {f.kind: f.value for f in db.scalars(select(TouchupFix).where(TouchupFix.fingerprint == fingerprint))}


def _count(db, change):
    settings = ctx().settings
    settings.set(db, FILES, str(max(0, int(settings.get(db, FILES) or 0) + change)))


def files_touched(db):
    """How many files have fixes: a running total kept as fixes are added and removed (never counted)."""
    return int(ctx().settings.get(db, FILES) or 0)


def set_fix(db, video, kind, value):
    """Set (or with `value` None, remove) one fix on a video's file, and build its header again, inside the edit's
    write. Returns None, or why the file couldn't be corrected (the fix isn't kept then). The file is read once, a
    bounded read of its index."""
    fingerprint = video.file.fingerprint
    fixes = fixes_of(db, fingerprint)
    had = bool(fixes)
    if fixes.get(kind) == value:
        return None
    wanted = dict(fixes)
    if value is None:
        wanted.pop(kind, None)
    else:
        wanted[kind] = value
    path = ctx().media / video.file.path
    part = None
    try:
        if wanted:
            try:
                built, part = build(fingerprint, path, wanted)
            except (mp4.CantFix, OSError) as problem:
                store_error(db, fingerprint, wanted, why(problem))
                return why(problem)
            store(db, fingerprint, wanted, built)
            db.flush()
            place(fingerprint, part)
            part = None
        else:
            db.execute(delete(TouchupHeader).where(TouchupHeader.fingerprint == fingerprint))
            header_path(fingerprint).unlink(missing_ok=True)
    finally:
        discard(part)
    row = db.get(TouchupFix, (fingerprint, kind))
    if value is None:
        if row is not None:
            db.delete(row)
    else:
        row = row or TouchupFix(fingerprint=fingerprint, kind=kind)
        row.value, row.set_at = value, utcnow()
        db.add(row)
    if had != bool(wanted):
        _count(db, 1 if wanted else -1)
    db.flush()
    # Every video of this file (a copy in another folder has the same fingerprint).
    ids = [i for i, _visible in library.videos_by_fingerprint(db, [fingerprint]).get(fingerprint, [])] or [video.id]
    try:
        library.picture_changed(db, ids)
    except OSError:
        ctx().log.exception("Couldn't mark pictures changed for %s", fingerprint)
    return None


def rebuild(fingerprint, path):
    """Build a waiting file's header (after a restore). Returns True when it was built."""
    with ctx().read() as db:
        fixes = fixes_of(db, fingerprint)
    if not fixes:
        with ctx().write() as db:
            db.execute(delete(TouchupHeader).where(TouchupHeader.fingerprint == fingerprint))
        return False
    built = part = error = None
    try:
        built, part = build(fingerprint, path, fixes)
    except (mp4.CantFix, OSError) as problem:
        error = why(problem)
    stored = False
    try:
        with ctx().write() as db:
            # Only for the fixes it was built from: an edit meanwhile built its own.
            if fixes_of(db, fingerprint) == fixes:
                if built is None:
                    store_error(db, fingerprint, fixes, error)
                else:
                    store(db, fingerprint, fixes, built)
                    db.flush()
                    place(fingerprint, part)
                    part, stored = None, True
    finally:
        discard(part)
    return stored
