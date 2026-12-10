"""Structured representation of screen observations."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class ScreenElement:
    element_id: str
    element_type: str
    text: str
    bounds: tuple[int, int, int, int]
    confidence: float
    source: str
    clickable: bool = False
    parent: str | None = None
    state: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["bounds"] = list(self.bounds)
        return result


@dataclass
class ScreenSnapshot:
    captured_at: str
    screen_width: int
    screen_height: int
    elements: list[ScreenElement] = field(default_factory=list)
    active_window: str = "Unknown"
    application_windows: list[dict[str, Any]] = field(default_factory=list)
    changed_percent: float = 0.0
    notes: list[str] = field(default_factory=list)

    @classmethod
    def create(cls, width: int, height: int) -> "ScreenSnapshot":
        return cls(
            captured_at=datetime.now(timezone.utc).isoformat(),
            screen_width=width,
            screen_height=height,
        )

    def add_element(self, element: ScreenElement) -> None:
        self.elements.append(element)

    def to_dict(self) -> dict[str, Any]:
        return {
            "captured_at": self.captured_at,
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
            "active_window": self.active_window,
            "application_windows": list(self.application_windows),
            "changed_percent": round(self.changed_percent, 2),
            "notes": self.notes,
            "elements": [element.to_dict() for element in self.elements],
        }

    def concise_text(self, limit: int = 45) -> str:
        lines = [
            f"Active window: {self.active_window}",
            f"Screen: {self.screen_width}x{self.screen_height}",
            f"Detected elements: {len(self.elements)}",
        ]
        for item in self.elements[:limit]:
            x, y, width, height = item.bounds
            lines.append(
                f"[{item.element_id}] {item.element_type}: {item.text[:140]} "
                f"(x={x}, y={y}, w={width}, h={height}; source={item.source})"
            )
        if len(self.elements) > limit:
            lines.append(f"... {len(self.elements) - limit} more elements omitted")
        return "\n".join(lines)
