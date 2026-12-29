# Touch-ups for Sanjuro

Corrects mistakes in how a video file says it should be shown, without changing the file. Its first fix is **Picture shape**,
for a picture that looks stretched or squeezed, such as a 4:3 film shown at 16:9: pick the right shape on the video's edit
page, in its **File** card.

Sanjuro then sends the file with a corrected header in place of its own, so every player shows it right. Nothing is encoded
again, and your media folder is only read. It works for H.264 video in MP4 files.

## Installing it

In Sanjuro, an admin installs it from **Library → Plugins → Browse**.

## What's here

| Path | What it is |
|---|---|
| `sanjuro_touchups/__init__.py` | Its manifest (`PLUGIN`): everything it does and uses. |
| `sanjuro_touchups/mp4.py` | Reads a file's index (`moov`) and writes a corrected copy. |
| `sanjuro_touchups/fixes.py` | A file's fixes: saving and removing one, and building its header. |
| `sanjuro_touchups/web.py` | The File card's control, and what it gives Sanjuro. |
| `sanjuro_touchups/signals.py`, `worker.py` | Headers that wait to be built, and the service that builds them. |
| `sanjuro_touchups/backup.py` | Its part of a backup. |
| `tests/` | Its tests, which run on Sanjuro's own test server. |

## Working on it

With a checkout of Sanjuro beside this one:

```
cd path/to/sanjuro
SANJURO_PLUGIN_PATH=path/to/plugin-touchups bin/dev run
bin/dev test-plugin path/to/plugin-touchups
```

## Releasing

1. Change `VERSION` in `sanjuro_touchups/__init__.py`, and commit.
2. Tag the commit `v` and the version (`v1.0.1`), and push the tag.

The release's notes are the titles of the pull requests since the one before that changed the plugin itself. People read
them when they're offered the update, so write those titles for them.

The **Release** workflow makes `touchups-<version>.zip` and publishes the release with it attached. Sanjuro's list of plugins
has it within about an hour.

## Licence

Apache License 2.0: see `LICENSE`.
