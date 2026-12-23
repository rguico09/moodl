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
        if status >= 500 or status == 429:
            advice = "Moodle is busy or down. Try again in a few minutes"
        elif status == 403:
            advice = "Moodle doesn't give you access to this"
        elif status == 404:
            advice = "Moodle couldn't find this. It may have been moved or removed"
        else:
            advice = "Moodle refused the request"
        super().__init__(f"{advice} (HTTP {status})")


class AjaxError(MoodlError):
    def __init__(self, method: str, code: str) -> None:
        self.code = code
        super().__init__(f"Moodle refused {method} ({code})")
