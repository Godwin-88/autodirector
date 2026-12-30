"""Media storage shared by the API and the worker.

Files are addressed by a relative key. They live under ``output/`` and, when
Backblaze B2 is configured, are mirrored there, because on some hosts (Render)
the API and the worker do not share a disk.
"""
import asyncio
from pathlib import Path

from core.config import get_settings

ROOT = Path("./output")


class MediaStore:
    def __init__(self):
        settings = get_settings()
        self.remote = bool(settings.b2_key_id and settings.b2_application_key)
        self._b2 = None

    def _client(self):
        if self._b2 is None:
            from services.delivery.b2_storage import B2StorageService
            self._b2 = B2StorageService()
        return self._b2

    def local(self, key: str) -> Path:
        """Local path for a key (the file may not exist yet)."""
        path = ROOT / key
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    async def save(self, key: str) -> str:
        """Mirror an already written local file. Returns the key."""
        if self.remote:
            b2 = self._client()
            await asyncio.to_thread(
                b2.client.upload_file, str(self.local(key)), b2.bucket, key)
        return key

    async def fetch(self, key: str) -> Path:
        """Return a local copy, downloading it when another host wrote it."""
        path = self.local(key)
        if not path.exists():
            if not self.remote:
                raise FileNotFoundError(key)
            b2 = self._client()
            part = path.with_name(path.name + ".part")
            await asyncio.to_thread(
                b2.client.download_file, b2.bucket, key, str(part))
            part.replace(path)
        return path

    def public_url(self, key: str) -> str:
        """Temporary URL that an outside service can read."""
        if not self.remote:
            raise RuntimeError("Backblaze B2 is not configured")
        return self._client().get_presigned_url(key, expires_in=3600)
