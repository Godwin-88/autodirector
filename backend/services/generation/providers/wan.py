"""Wan 2.1 provider via Alibaba DashScope (legacy, backward compatible).

This is a refactor of the original ``WanClient`` into the
``VideoGenProvider`` interface. Behavior is unchanged; the rest of the
pipeline can now swap it out for CogVideoX.
"""
import asyncio
from pathlib import Path

import httpx

from core.config import get_settings
from core.logging import get_logger

from services.generation.providers.base import (
    VideoGenAPIError,
    VideoGenProvider,
    VideoGenTimeoutError,
)

logger = get_logger("providers.wan")

POLL_INTERVAL_SECS = 10


class WanProvider(VideoGenProvider):
    """Wan 2.1 text-to-video via DashScope."""

    name = "wan"

    def __init__(self):
        settings = get_settings()
        self.api_key = settings.wan_api_key
        self.base_url = settings.wan_api_base_url
        self.timeout_secs = settings.wan_job_timeout_secs
        self.talking_model = settings.wan_talking_model
        self.talking_resolution = settings.wan_talking_resolution

    async def submit_job(
        self,
        prompt: str,
        negative_prompt: str,
        duration_secs: int = 8,
        resolution: str = "1920*1080",
    ) -> str:
        """Submit a video generation job to Wan API. Returns job_id."""
        return await self._create_task({
            "model": "wan2.1-t2v-plus",
            "input": {
                "prompt": prompt,
                "negative_prompt": negative_prompt,
            },
            "parameters": {
                "size": resolution,
                "duration": duration_secs,
            },
        })

    async def _create_task(self, body: dict) -> str:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{self.base_url}/services/aigc/video-generation/video-synthesis",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "X-DashScope-Async": "enable",
                },
                json=body,
                timeout=60,
            )
            if resp.status_code != 200:
                raise VideoGenAPIError(
                    f"Submit failed: {resp.status_code} {resp.text}"
                )
            job_id = resp.json().get("output", {}).get("task_id", "")
            if not job_id:
                raise VideoGenAPIError(f"Submit returned no task_id: {resp.text}")
            logger.info("wan_job_submitted", job_id=job_id)
            return job_id

    async def poll_status(self, task_id: str) -> dict:
        """Poll Wan API for job status."""
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{self.base_url}/tasks/{task_id}",
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=30,
            )
            if resp.status_code != 200:
                raise VideoGenAPIError(
                    f"Poll failed: {resp.status_code} {resp.text}"
                )
            return resp.json()

    async def download_clip(self, task_id: str, output_path: str) -> Path:
        """Poll until SUCCEEDED, then download video."""
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        polls = max(1, self.timeout_secs // POLL_INTERVAL_SECS)
        for _ in range(polls):
            data = (await self.poll_status(task_id)).get("output", {})
            status = data.get("task_status", "")
            if status == "SUCCEEDED":
                video_url = data.get("video_url", "")
                if not video_url:
                    raise VideoGenAPIError("No video_url in succeeded response")
                async with httpx.AsyncClient() as client:
                    resp = await client.get(video_url, timeout=120)
                    if resp.status_code != 200:
                        raise VideoGenAPIError(
                            f"Clip download failed: {resp.status_code}"
                        )
                    output.write_bytes(resp.content)
                logger.info("wan_clip_downloaded", task_id=task_id, path=str(output))
                return output
            if status not in ("PENDING", "RUNNING"):
                raise VideoGenAPIError(
                    f"Job {status or 'UNKNOWN'}: "
                    f"{data.get('code', '')} {data.get('message', '')}".strip()
                )
            await asyncio.sleep(POLL_INTERVAL_SECS)
        raise VideoGenTimeoutError(
            f"Job {task_id} did not complete in {self.timeout_secs}s"
        )

    async def generate(
        self,
        prompt: str,
        negative_prompt: str,
        output_path: str,
        duration_secs: int = 8,
        resolution: str = "1920*1080",
        episode_id: str = "",
    ) -> Path:
        """Convenience: submit -> poll -> download."""
        job_id = await self.submit_job(
            prompt, negative_prompt, duration_secs, resolution
        )
        return await self.download_clip(job_id, output_path)

    async def generate_talking_shot(
        self,
        image_url: str,
        audio_url: str,
        prompt: str,
        negative_prompt: str,
        output_path: str,
        duration_secs: int,
    ) -> Path:
        """Wan 2.7 image-to-video driven by a voice track (lip-sync)."""
        job_id = await self._create_task({
            "model": self.talking_model,
            "input": {
                "prompt": prompt,
                "negative_prompt": negative_prompt,
                "media": [
                    {"type": "first_frame", "url": image_url},
                    {"type": "driving_audio", "url": audio_url},
                ],
            },
            "parameters": {
                "resolution": self.talking_resolution,
                "duration": duration_secs,
                # Keep our own art direction: no automatic prompt rewriting.
                "prompt_extend": False,
                "watermark": False,
            },
        })
        return await self.download_clip(job_id, output_path)


# Register with the provider registry
from services.generation.providers import register_provider  # noqa: E402

register_provider("wan", WanProvider)