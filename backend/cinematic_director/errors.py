"""Errors the UI and CLI can show as a sentence."""


class UserFacingError(Exception):
    """A problem we can explain without a traceback."""

    def __init__(self, message: str, status_code: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class JobCancelled(Exception):
    """Raised between chunks of work when the user cancels a job."""
