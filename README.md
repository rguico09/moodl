# moodl

A read-only terminal client for University of Bath Moodle. Personal project, not affiliated with the University.

**Status:** early development. Courses, deadlines and files work. Grades and news are next.

## Set up

Needs macOS, [uv](https://docs.astral.sh/uv/) and Google Chrome.

```bash
uv sync
uv run moodl login    # opens Chrome; sign in with your University account
uv run moodl status   # checks the saved session
uv run moodl logout   # removes the saved session, data and Chrome profile
```

## Use

```bash
uv run moodl courses
uv run moodl due --days 30
uv run moodl show CM12345      # a code, or part of the course name
uv run moodl get CM12345 7     # item 7 from `show`, or part of its name
uv run moodl sync CM12345      # leave out the course to sync them all
uv run moodl open CM12345 7    # leave out the number to open the course
uv run moodl due --json | jq
```

Courses are saved for 24 hours and deadlines for 15 minutes. Course contents are saved for an hour. Add `--refresh` to fetch them again.

### Syncing files

`get` and `sync` save files to `~/Moodle/<course>/<section>/`. Later syncs fetch only what changed. Use `get --to <folder>` to save one item somewhere else.

- It never deletes anything. If you edited a file that also changed on Moodle, the new version is saved beside yours.
- Moodle records each newly downloaded file as viewed, and may mark it as done if the course tracks completion. Folders are recorded as viewed on every sync.
- Only files and folders are downloaded, not web pages, links, recordings or assignment attachments.
- `~/Moodle/.moodl-sync.json` remembers what was downloaded. Without it, moodl compares files again.

To use another main folder, put `sync_dir = "~/Documents/Moodle"` in `~/.config/moodl/config.toml`.

If Microsoft asks whether to stay signed in, choosing "Yes" may let moodl renew an expired session without asking you again.

## How it handles your account

- You type your password and MFA code into Microsoft's own page. moodl never reads them.
- Your Moodle session cookie is stored in the macOS Keychain and sent only to Moodle. Files come from the University's Amazon storage, which never receives the cookie.
- A separate Chrome profile in `~/.local/share/moodl/` keeps your Microsoft sign-in. Treat that folder as private.

## Development

```bash
uv run pytest
uv run ruff check
uv run pyright
```
