"""HTTP client and Status model for the Gemini-Explainer Web API."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import time
from typing import Any

import requests


@dataclass(frozen=True)
class Status:
    """Represents the processing status of an uploaded presentation."""

    status: str
    filename: str | None
    timestamp: datetime | None
    explanation: list[dict[str, Any]] | None

    def is_done(self) -> bool:
        """Return True when processing is complete."""
        return self.status == "done"

    def is_pending(self) -> bool:
        """Return True while the upload is still waiting to be processed."""
        return self.status == "pending"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Status":
        """Parse a Web API status JSON payload into a Status object."""
        raw_ts = payload.get("timestamp")
        parsed_ts = datetime.fromisoformat(raw_ts) if raw_ts else None
        return cls(
            status=str(payload["status"]),
            filename=payload.get("filename"),
            timestamp=parsed_ts,
            explanation=payload.get("explanation"),
        )


class ExplainerClient:
    """Client for interacting with the Gemini-Explainer Web API."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:5000",
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def upload(self, file_path: str | Path) -> str:
        """Upload a .pptx file and return its UID."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"Presentation file not found: {path}")

        url = f"{self.base_url}/upload"
        with path.open("rb") as fh:
            files = {
                "file": (
                    path.name,
                    fh,
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                )
            }
            response = requests.post(url, files=files, timeout=self.timeout)

        response.raise_for_status()
        uid = response.json().get("uid")
        if not uid:
            raise ValueError("Web API response did not contain a 'uid'.")
        return str(uid)

    def status(self, uid: str) -> Status:
        """Fetch upload status for a UID and return a parsed Status object."""
        url = f"{self.base_url}/status/{uid}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        return Status.from_dict(response.json())

    def wait_for_completion(
        self,
        uid: str,
        poll_interval: float = 1.0,
        max_wait: float = 60.0,
    ) -> Status:
        """Poll until the presentation is done or max_wait seconds elapse."""
        deadline = time.monotonic() + max_wait
        while True:
            current = self.status(uid)
            if current.is_done():
                return current
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Presentation '{uid}' was not finished within {max_wait}s."
                )
            time.sleep(poll_interval)
