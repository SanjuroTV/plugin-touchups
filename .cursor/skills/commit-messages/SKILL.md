---
name: commit-messages
description: >-
  Writes Sanjuro git commit messages as one short conversational sentence
  about the change, with a brief note only when something was fixed, and
  without a Co-authored-by trailer or personal details. Use when writing,
  amending, rewriting, or reviewing a commit message, or when the user
  asks to commit.
---

# Commit messages

A commit message relays the change. It does not relay the motivation or the process.

## Write it

- One or two short sentences, in conversational language. Say what changed.
- If something was fixed, a brief explanation of the nature of the fix is enough.
- Mention a technology when the name is the change (Docker, the API, OMDb). Do not explain how it works.
- Leave out how it was tested, which files moved, query plans, migrations, and plan filenames.
- No `Co-authored-by` trailer, and no conventional-commit prefix (`feat:`, `fix:`).
- Do not leave personal information in the commit. Anonymize/sanitize things related to personal collection or detail.
- Small related fixes to changes already committed: on a branch with a pull request, make a new commit, so nothing
  already pushed is rewritten. Amend only commits that have no pull request (a direct push to `master`, a branch
  without one yet).
- The subject is the message. Use a body only when a second sentence would make the subject a paragraph.

## Examples

Overlong:

```
Match JSON imports to videos by file path instead of video id. Ids are handed out by each server's own scans, so an export from one server applied to another wrote each video's metadata onto whichever video had the same number there.

Co-authored-by: Cursor <cursoragent@cursor.com>
```

The change:

```
Match JSON imports by file path, since each server numbers its videos itself
```

A fix, with the nature and nothing else:

```
Fix the Library tab in Add to collection, which was sending the internal id
```

Several features, still one sentence:

```
Replace Watch later with My List, for movies, episodes, and whole series
```
