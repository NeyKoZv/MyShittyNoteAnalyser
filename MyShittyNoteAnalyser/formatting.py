"""Small display-formatting helpers shared by the panels and dialogs."""


def format_duration(seconds: float) -> str:
    """Format a duration for the UI.

    Under a minute this reads as ``"4.2s"``; beyond that it becomes
    ``"1:04.2"`` so long recordings stay readable.
    """
    seconds = max(0.0, float(seconds))
    minutes, secs = divmod(seconds, 60)
    if minutes >= 1:
        return f"{int(minutes)}:{secs:04.1f}"
    return f"{secs:.1f}s"
