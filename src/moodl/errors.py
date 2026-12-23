"""Errors shown to the user. Messages must never contain cookies or session keys."""


class MoodlError(Exception):
    """An expected failure with a message suitable for the terminal."""


class SessionExpired(MoodlError):
    def __init__(self) -> None:
        super().__init__("You're not signed in to Moodle. Run: moodl login")


class OfflineError(MoodlError):
    """Moodle could not be reached, so older saved data may be shown instead."""


class HttpStatusError(MoodlError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"Moodle returned HTTP {status}")


class AjaxError(MoodlError):
    def __init__(self, method: str, code: str) -> None:
        self.code = code
        super().__init__(f"Moodle refused {method} ({code})")
