"""Touch-ups: corrects mistakes in a file's header without touching the file. Sanjuro sends the file with a corrected
header in place of its own (`provides["media_header"]`), so every player shows it as corrected; nothing is
re-encoded and the media folder stays read-only. Its first fix is Picture shape, for a picture shown at the wrong
shape (a 4:3 film stretched to 16:9). A plugin (Sanjuro’s docs/plans/2026-12-08-19-25-00-plugins.md); the feature's own plan
is Sanjuro’s docs/plans/2026-12-14-22-34-04-touchups.md.

- `mp4`: reading a file's index (`moov`) and writing a corrected copy.
- `fixes`: a file's fixes, building its header into the plugin's folder, saving and removing a fix.
- `web`: the File card's Picture shape on a video's edit page, what it provides the core, its line on Manage.
- `signals`, `worker`: headers that wait to be built (after a restore), and the service that builds them.
- `backup`: its part of a backup, the fixes.
"""

from sanjuro.plugin_api import BackupSection, Change, Event, Plugin, Read, Slot

from . import models  # noqa: F401  (its tables, for the metadata)

NAME = "touchups"
# The release: `v` and this is its tag.
VERSION = "1.0.0"


def ctx():
    from sanjuro.plugin_api import context

    return context(NAME)


def _part(module, name):
    def run(*args, **kwargs):
        import importlib

        return getattr(importlib.import_module(f"{__name__}.{module}"), name)(*args, **kwargs)

    return run


def _signal(name):
    def run(ctx, db, **data):
        from . import signals

        return getattr(signals, name)(db, **data)

    return run


def _services():
    from .worker import SERVICE

    return (SERVICE,)


def _export(ctx, db, out):
    from . import backup

    return backup.export(db, out)


def _replace(ctx, db, section):
    from . import backup

    return backup.replace(db, section)


PLUGIN = Plugin(
    name=NAME,
    label="Touch-ups",
    version=VERSION,
    description="Corrects mistakes in a file’s header as Sanjuro sends it, without changing the file: a picture "
    "shown at the wrong shape, for a start.",
    in_short={"files": "Only their headers, to correct them as they’re sent. The files aren’t changed."},
    api="1.1",
    license="Apache-2.0",
    package=__name__,
    tables=("touchup_fixes", "touchup_headers"),
    reads=(
        Read("videos", "which file each video plays"),
        Read("media_files", "each video's file: where it is, its fingerprint, and its size and codec"),
    ),
    events=(
        Event("videos.added", _signal("on_new_videos"), "a file with touch-ups was found again, or restored, to build its header"),
    ),
    changes=Change(_part("web", "before_change"), _part("web", "after_change"), "to save the File card’s Picture shape"),
    services=_services(),
    media="it reads each touched-up file's index (its moov), never the video itself",
    slots=(Slot("video_file", "touchups/file.html", _part("web", "file_part"), "Adds Picture shape to a video’s File card"),),
    scripts=("js/touchups.js",),
    stylesheet="css/touchups.css",
    status=_part("web", "status_line"),
    provides={"media_header": _part("web", "media_header"), "display_shape": _part("web", "display_shape")},
    backup=BackupSection(1, _export, _replace, "its fixes (the corrected headers are built again)"),
)
