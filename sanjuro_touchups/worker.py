"""Building headers that wait (`pending`): after a restore, whose fixes come back without the plugin's folder, and
for a file a scan found again. A service in the server (started when `NIGHTLY` is on); under `bin/dev`,
`flask plugins run touchups` takes one turn.

Each turn reads a few waiting headers from the partial index of them, builds each (one bounded read of the file's
index), and tells the core their pictures changed, so stills and previews follow the corrected shape.

While the plugin is off it hears no `videos.added`, so a file found or changed then has no header for it. When the
service starts, and each time the plugin is turned back on (`setup`), it walks the fixes in their primary key's order,
a batch a turn, from where a setting says, and marks such files' headers to wait.
"""

from sqlalchemy import select

from sanjuro.plugin_api import Service, library
from sanjuro.plugin_api.models import MediaFile
from . import ctx, fixes
from .models import TouchupFix, TouchupHeader

NAME = "headers"
TURN = 20
CATCH_UP = 200
IDLE_S = 3600
START_DELAY_S = 90
# The catch-up's place: "at:<fingerprint>" (from after it), or "" when there's none to do.
CATCH_UP_AT = "catch_up_at"


def setup(_app):
    with ctx().write() as db:
        ctx().settings.set(db, CATCH_UP_AT, "at:")


def catch_up():
    """One batch of the walk: a file with fixes and no header in use for it waits to be built. Returns whether
    there's more."""
    with ctx().write() as db:
        at = ctx().settings.get(db, CATCH_UP_AT) or ""
        if not at.startswith("at:"):
            return False
        prints = list(dict.fromkeys(db.scalars(
            select(TouchupFix.fingerprint).where(TouchupFix.fingerprint > at[3:]).order_by(TouchupFix.fingerprint, TouchupFix.kind).limit(CATCH_UP)
        )))  # fmt: skip
        if not prints:
            ctx().settings.set(db, CATCH_UP_AT, "")
            return False
        found = {}
        for fix in db.scalars(select(TouchupFix).where(TouchupFix.fingerprint.in_(prints))):
            found.setdefault(fix.fingerprint, {})[fix.kind] = fix.value
        headers = {h.fingerprint: h for h in db.scalars(select(TouchupHeader).where(TouchupHeader.fingerprint.in_(prints)))}
        files = {}
        for file in db.scalars(select(MediaFile).where(MediaFile.fingerprint.in_(prints))):
            files.setdefault(file.fingerprint, []).append(file)
        for fingerprint, wanted in found.items():
            header = headers.get(fingerprint)
            if header is not None and header.state in ("pending", "failed") and header.fixes == fixes.describe(wanted):
                continue
            if header is not None and header.fixes == fixes.describe(wanted) and any(fixes.in_effect(header, f) for f in files.get(fingerprint, [])):
                continue
            if fingerprint not in files:
                continue  # no file here has it: it's built when a scan finds one
            fixes.store(db, fingerprint, wanted, pending=True)
        ctx().settings.set(db, CATCH_UP_AT, f"at:{prints[-1]}")
    return True


def step(_app):
    more = catch_up()
    with ctx().read() as db:
        waiting = list(db.scalars(select(TouchupHeader.fingerprint).where(TouchupHeader.state == "pending").order_by(TouchupHeader.fingerprint).limit(TURN)))
        paths = {}
        if waiting:
            rows = db.execute(select(MediaFile.fingerprint, MediaFile.path).where(MediaFile.fingerprint.in_(waiting))).all()
            for fingerprint, path in rows:
                paths.setdefault(fingerprint, path)
    for fingerprint in waiting:
        path = paths.get(fingerprint)
        if path is None:
            # No file here has it (yet): it waits no more, and is built when a scan finds the file.
            with ctx().write() as db:
                row = db.get(TouchupHeader, fingerprint)
                if row is not None and row.state == "pending":
                    db.delete(row)
            continue
        if fixes.rebuild(fingerprint, ctx().media / path):
            with ctx().write() as db:
                ids = [i for i, _visible in library.videos_by_fingerprint(db, [fingerprint]).get(fingerprint, [])]
                library.picture_changed(db, ids)
    return 0 if more or len(waiting) == TURN else IDLE_S


SERVICE = Service(NAME, step, start_delay_s=START_DELAY_S, error_wait_s=300, setup=setup)
