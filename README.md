# moodl

University of Bath Moodle in your terminal: deadlines, files, grades and announcements.

moodl only reads from Moodle. It never submits work, posts, or starts a quiz. It's a personal project, not affiliated with the University.

## Install

You need macOS, [uv](https://docs.astral.sh/uv/) and Google Chrome. From this folder:

```bash
uv tool install --editable .    # makes `moodl` work in any folder
moodl --install-completion      # optional: press Tab to complete courses and items
moodl login                     # opens Chrome; sign in with your University account
```

Open a new terminal window after installing completion.

`--editable` means changes to the code take effect straight away. If you move this folder, or the dependencies change, run the install command again with `--force`.

## Browse in full screen

Run `moodl` by itself to see your courses, deadlines and course contents side by side.

| Key | Action |
|---|---|
| `j` / `k` or arrows | Move down / up. `g` and `G` jump to the top and bottom |
| `tab`, or `h` / `l` | Switch pane |
| `enter` | Show a course's contents, or open an item in your browser |
| `o` | Open the highlighted course, item or deadline in your browser |
| `d` | Download the highlighted file or folder |
| `/` | Filter a course's contents by name. `esc` clears the filter |
| `r` | Refresh the current pane |
| `q` | Quit |

## Commands

| Command | What it does |
|---|---|
| `moodl due` | Deadlines in the next 14 days, plus recent unsubmitted work. `--days 30` looks further ahead |
| `moodl courses` | Your courses and their codes |
| `moodl show CM12345` | A course's files, links and activities, numbered |
| `moodl get CM12345 7` | Download item 7. `--to <folder>` saves it somewhere else |
| `moodl sync CM12345` | Download everything new or changed. Leave out the course to sync them all |
| `moodl grades` | Marks from every course. Name a course to read its feedback; `--all` includes ungraded work |
| `moodl news` | Announcements and unread notifications. Name a course to see only its announcements |
| `moodl read 123456` | One announcement, by its ID from `moodl news` |
| `moodl open CM12345 7` | Open item 7 in your browser. Leave out the number to open the course |
| `moodl status` | Check that you're signed in |
| `moodl logout` | Remove your session, saved data and Chrome profile from this Mac |

You can use part of a name instead of a course code or item number, such as `moodl get CM12345 "problem sheet 4"`. Run `moodl <command> --help` for all options.

`due` marks a task with `-` when it's in Moodle's calendar but not on its to-do list. Usually you've already submitted it, or there's nothing to submit online.

### Use in scripts

Commands that list things accept `--json`:

```bash
moodl due --json | jq -r '.[] | "\(.when)  \(.title)"'
```

## Downloads

`get` and `sync` save files to `~/Moodle/<course>/<section>/`.

- **Nothing is deleted.** If you edited a file that also changed on Moodle, the new version is saved beside yours.
- **Only files and folders are downloaded**, not web pages, links, recordings or attachments.
- **Moodle can see it.** Each new file is recorded as viewed, and may be marked as done if the course tracks completion. Folders are recorded on every sync.

moodl keeps track of downloads in `.moodl-sync.json` inside that folder. If you delete it, moodl compares the files again.

## Settings

Optional, in `~/.config/moodl/config.toml`:

```toml
sync_dir = "~/Documents/Moodle"
base_url = "https://moodle.bath.ac.uk"
```

## Saved data

To stay fast and avoid loading Moodle, results are reused: courses for 24 hours, course contents for an hour, and everything else for 15 minutes. Add `--refresh` to fetch them again. If you're offline, moodl shows the last saved copy and tells you how old it is.

## Your account and privacy

- You type your password and MFA code into Microsoft's own page. moodl never reads them.
- Your Moodle session is kept in the macOS Keychain and sent only to Moodle. Files come from Amazon storage, which never receives it.
- `~/.local/share/moodl/` holds saved results, including grades and feedback, and a Chrome profile that remembers your Microsoft sign-in. Keep that folder private.

## If something goes wrong

| Problem | Try |
|---|---|
| "You're not signed in" | `moodl login`. Sessions expire, and Microsoft may then want your passkey or MFA again, which only you can provide |
| macOS asks about Keychain access | Allow it if you just ran moodl; that's where your session is kept |
| Something is missing or out of date | Add `--refresh` |
| Tab doesn't suggest a course's items | Run `moodl show` for that course first; suggestions come from saved data |
| "moodl hit a bug" | Run it again as `MOODL_DEBUG=1 moodl ...` to see where. Check the output for private details before sharing it |

## Development

```bash
uv sync
uv run pytest
uv run ruff check
uv run pyright
```

Tests use a simulated Moodle and never touch your account. Pushing to `dev` opens a pull request into `main`.
