"""Failures of a download that no other exception describes. They keep the kind of the failure apart from its text."""


class MissingCookiesError(ValueError):
    "The file opens only in a logged in browser, and there are no cookies of one."


class VideoDownloadError(RuntimeError):
    "yt-dlp has an extractor for the address, but could not download it."


class OpenedOnlyOnceError(RuntimeError):
    "The activity did not arrive, and is not tried again by itself, because each try logs a view."


class PartlyDownloadedActivityError(OpenedOnlyOnceError):
    "Some videos of the activity arrived, and the others are not tried again by themselves."
