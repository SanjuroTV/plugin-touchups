"""Touch-ups' tables. Its migrations (`migrations/`) make them; uninstalling drops them."""

from datetime import datetime

from sqlalchemy import DateTime, Float, Index, Integer, PrimaryKeyConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from sanjuro.plugin_api.models import Base


class TouchupFix(Base):
    """One fix to one file, by the file's fingerprint: a moved or renamed file keeps it, and a backup carries it; a
    rewritten file (a new fingerprint) starts without it. `kind` is the fix (`"shape"`), `value` what it says
    (`"4:3"`)."""

    __tablename__ = "touchup_fixes"
    __table_args__ = (PrimaryKeyConstraint("fingerprint", "kind"), {"sqlite_with_rowid": False})

    fingerprint: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(32))
    set_at: Mapped[datetime] = mapped_column(DateTime)


class TouchupHeader(Base):
    """A file's corrected header, built from its fixes (`fixes`, as `fixes.describe` writes them): `ready` when
    `<key>.moov` in the plugin's folder replaces the file's bytes `start` to `start + length`, for the file as it was
    (`size`, `mtime`); `pending` while it waits to be built (after a restore); `failed` with why (`error`), when the
    file couldn't be corrected."""

    __tablename__ = "touchup_headers"
    __table_args__ = (Index("ix_touchup_headers_state", "state", "fingerprint"),)

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    fixes: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(Text)
    start: Mapped[int | None] = mapped_column(Integer)
    length: Mapped[int | None] = mapped_column(Integer)
    size: Mapped[int | None] = mapped_column(Integer)
    mtime: Mapped[float | None] = mapped_column(Float)
    built_at: Mapped[datetime | None] = mapped_column(DateTime)
