"""Touch-ups' part of a backup: its fixes, by file fingerprint. Not the headers: a restore leaves the plugin's folder
behind, and `videos.added` (which a restore sends for every video) has the service build them again. Section
version 1.

The export walks `touchup_fixes` by its primary key, a chunk at a time: approved by the maintainer on 2026-12-14
(Sanjuro’s docs/plans/2026-12-14-22-34-04-touchups.md), in the backup job only, which runs in a background thread.
"""

from sqlalchemy import or_, select

from sanjuro.plugin_api.models import utcnow
from . import fixes
from .models import TouchupFix

CHUNK = 1000
KINDS = {fixes.SHAPE: set(fixes.SHAPES)}


def export(db, out):
    found, after = [], ("", "")
    while True:
        rows = list(
            db.scalars(
                select(TouchupFix)
                .where(or_(TouchupFix.fingerprint > after[0], (TouchupFix.fingerprint == after[0]) & (TouchupFix.kind > after[1])))
                .order_by(TouchupFix.fingerprint, TouchupFix.kind)
                .limit(CHUNK)
            )
        )
        if not rows:
            break
        found += [{"fingerprint": r.fingerprint, "kind": r.kind, "value": r.value} for r in rows]
        after = (rows[-1].fingerprint, rows[-1].kind)
    out.json("fixes.json", {"fixes": found})
    return {"fixes": len(found)}


def replace(db, section):
    """Load a backup's fixes into the library being restored; anything unreadable is left out."""
    count, files = 0, set()
    for entry in section.json("fixes.json", {}).get("fixes") or []:
        if not isinstance(entry, dict):
            continue
        fingerprint, kind, value = entry.get("fingerprint"), entry.get("kind"), entry.get("value")
        if not (isinstance(fingerprint, str) and 0 < len(fingerprint) <= 64 and value in KINDS.get(kind, ())):
            continue
        if db.get(TouchupFix, (fingerprint, kind)) is None:
            db.add(TouchupFix(fingerprint=fingerprint, kind=kind, value=value, set_at=utcnow()))
            count += 1
            files.add(fingerprint)
    db.flush()
    fixes.ctx().settings.set(db, fixes.FILES, str(len(files)))
    return {"fixes": count}
