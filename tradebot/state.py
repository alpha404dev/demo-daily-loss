"""Where the daily-loss record lives (stub: interface only, behavior not written yet)."""
from pathlib import Path


class JsonFileStateStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
