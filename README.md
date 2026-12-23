# moodl

A read-only terminal client for University of Bath Moodle. Personal project, not affiliated with the University.

**Status:** early development. Signing in, listing courses and checking deadlines work so far.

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
uv run moodl open CM12345      # a code, or part of the course name
uv run moodl due --json | jq
```

Courses are saved for 24 hours and deadlines for 15 minutes. Add `--refresh` to fetch them again.

If Microsoft asks whether to stay signed in, choosing "Yes" may let moodl renew an expired session without asking you again.

## How it handles your account

- You type your password and MFA code into Microsoft's own page. moodl never reads them.
- Your Moodle session cookie is stored in the macOS Keychain and sent only to Moodle.
- A separate Chrome profile in `~/.local/share/moodl/` keeps your Microsoft sign-in. Treat that folder as private.

## Development

```bash
uv run pytest
uv run ruff check
uv run pyright
```
