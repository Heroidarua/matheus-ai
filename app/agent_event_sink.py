"""Transport-neutral event sink contract for agent runtime events."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(slots=True)
class AgentEventSink:
    """Publish agent events without coupling the runner to HTTP or SSE."""

    emit: Callable[[dict[str, Any]], None]

    def publish(self, event: dict[str, Any]) -> None:
        self.emit(dict(event))

    def publish_file(self, file_metadata: dict[str, Any]) -> None:
        self.publish({"event": "files", "files": [file_metadata]})

    def publish_image(
        self, image_data: str, mime_type: str, prompt: str, model: str
    ) -> None:
        self.publish({
            "event": "image",
            "image_data": image_data,
            "mime_type": mime_type,
            "prompt": prompt[:1800],
            "model": model,
        })
