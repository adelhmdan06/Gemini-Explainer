"""HTTP client, Status, and UploadSummary models for the Gemini-Explainer Web API."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import time
from typing import Any
from urllib.parse import quote

import requests


def _parse_iso_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass(frozen=True)
class Status:
    """Represents the processing status of an uploaded presentation."""

    uid: str | None
    status: str
    filename: str | None
    upload_time: datetime | None
    finish_time: datetime | None
    explanation: list[dict[str, Any]] | None
    email: str | None = None
    error_message: str | None = None

    @property
    def timestamp(self) -> datetime | None:
        """Backward-compatible alias for upload_time."""
        return self.upload_time

    def is_done(self) -> bool:
        """Return True when processing completed successfully."""
        return self.status == "done"

    def is_pending(self) -> bool:
        """Return True while the upload is queued and waiting."""
        return self.status == "pending"

    def is_processing(self) -> bool:
        """Return True while the explainer is actively processing the file."""
        return self.status == "processing"

    def is_failed(self) -> bool:
        """Return True when processing failed."""
        return self.status == "failed"

    def is_terminal(self) -> bool:
        """Return True when processing reached a final state (done or failed)."""
        return self.status in {"done", "failed"}

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Status":
        """Parse a Web API status JSON payload into a Status object."""
        raw_upload = payload.get("upload_time") or payload.get("timestamp")
        return cls(
            uid=payload.get("uid"),
            status=str(payload["status"]),
            filename=payload.get("filename"),
            upload_time=_parse_iso_datetime(raw_upload),
            finish_time=_parse_iso_datetime(payload.get("finish_time")),
            explanation=payload.get("explanation"),
            email=payload.get("email"),
            error_message=payload.get("error_message"),
        )


@dataclass(frozen=True)
class UploadSummary:
    """Brief metadata for a past upload returned by the /history endpoint."""

    uid: str
    filename: str
    upload_time: datetime | None
    finish_time: datetime | None
    status: str
    error_message: str | None = None
    processing_duration: float | None = None

    def is_done(self) -> bool:
        return self.status == "done"

    def is_failed(self) -> bool:
        return self.status == "failed"

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UploadSummary":
        return cls(
            uid=str(payload["uid"]),
            filename=str(payload["filename"]),
            upload_time=_parse_iso_datetime(payload.get("upload_time")),
            finish_time=_parse_iso_datetime(payload.get("finish_time")),
            status=str(payload["status"]),
            error_message=payload.get("error_message"),
            processing_duration=payload.get("processing_duration"),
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

    def upload(
        self,
        file_path: str | Path,
        email: str | None = None,
    ) -> str:
        """Upload a .pptx file (optionally associated with an email) and return its UID."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"Presentation file not found: {path}")

        url = f"{self.base_url}/upload"
        data: dict[str, str] = {}
        if email is not None:
            data["email"] = email

        with path.open("rb") as fh:
            files = {
                "file": (
                    path.name,
                    fh,
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                )
            }
            response = requests.post(
                url,
                files=files,
                data=data or None,
                timeout=self.timeout,
            )

        response.raise_for_status()
        uid = response.json().get("uid")
        if not uid:
            raise ValueError("Web API response did not contain a 'uid'.")
        return str(uid)

    def status(
        self,
        uid: str | None = None,
        *,
        email: str | None = None,
        filename: str | None = None,
    ) -> Status:
        """Fetch upload status by UID or by (email, filename) and return a Status object."""
        using_uid = uid is not None
        using_email_file = email is not None or filename is not None

        if using_uid and using_email_file:
            raise ValueError("Provide either 'uid' OR ('email' and 'filename'), not both.")
        if not using_uid and not (email and filename):
            raise ValueError("Provide either 'uid' OR both 'email' and 'filename'.")

        if using_uid:
            url = f"{self.base_url}/status/{uid}"
            response = requests.get(url, timeout=self.timeout)
        else:
            url = f"{self.base_url}/status"
            response = requests.get(
                url,
                params={"email": email, "filename": filename},
                timeout=self.timeout,
            )

        response.raise_for_status()
        return Status.from_dict(response.json())

    def history(self, email: str) -> list[UploadSummary]:
        """Fetch upload history summaries for a given user email."""
        encoded_email = quote(email.strip(), safe="")
        url = f"{self.base_url}/history/{encoded_email}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        return [UploadSummary.from_dict(item) for item in response.json()]

    def wait_for_completion(
        self,
        uid: str | None = None,
        *,
        email: str | None = None,
        filename: str | None = None,
        poll_interval: float = 1.0,
        max_wait: float = 60.0,
    ) -> Status:
        """Poll until the presentation reaches a terminal state (done/failed) or times out."""
        deadline = time.monotonic() + max_wait
        while True:
            current = self.status(uid, email=email, filename=filename)
            if current.is_terminal():
                return current
            if time.monotonic() >= deadline:
                target = uid or f"{email}:{filename}"
                raise TimeoutError(
                    f"Presentation '{target}' was not finished within {max_wait}s."
                )
            time.sleep(poll_interval)
