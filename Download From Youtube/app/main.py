"""FastAPI entrypoint for TubeWave — YouTube to MP3, FLAC, and WAV converter."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import AsyncIterator, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.downloader import (
    AudioFormat,
    ConvertedAudio,
    DownloadError,
    build_content_disposition,
    download_and_convert_audio,
    fetch_video_info,
    get_auth_status,
    get_ffmpeg_path,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("tubewave.api")

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="TubeWave — YouTube Audio Downloader",
    description="Convert and download YouTube videos to MP3, FLAC, and WAV.",
    version="1.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "Content-Length", "X-Audio-Format"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class VideoInfoRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=500, description="YouTube video URL")
    cookies_txt: str | None = Field(
        default=None,
        max_length=250_000,
        description="Optional Netscape cookies.txt for authenticated cloud requests (ephemeral, never stored)",
    )


class DownloadRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=500, description="YouTube video URL")
    format: AudioFormat = Field(default="mp3", description="Target audio format: mp3, flac, or wav")
    quality: str | None = Field(
        default=None,
        description="Format quality: bitrate for mp3 (128/192/256/320), compression for flac (0/5/8), bit depth for wav (16/24)",
    )
    sample_rate: Literal["44100", "48000"] = Field(default="44100", description="Audio sample rate in Hz")
    cookies_txt: str | None = Field(
        default=None,
        max_length=250_000,
        description="Optional Netscape cookies.txt for authenticated cloud requests (ephemeral, never stored)",
    )


@app.exception_handler(DownloadError)
async def download_error_handler(_request, exc: DownloadError) -> JSONResponse:
    payload: dict[str, str] = {"detail": exc.message}
    if exc.hint:
        payload["hint"] = exc.hint
    if exc.code:
        payload["code"] = exc.code
    return JSONResponse(status_code=exc.status_code, content=payload)


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend assets not found.")
    return FileResponse(index_path)


@app.get("/api/health")
async def health_check() -> dict[str, object]:
    ffmpeg_path = get_ffmpeg_path()
    auth_status = get_auth_status()
    return {
        "status": "ok",
        "service": "TubeWave",
        "version": "1.2.0",
        "formats": ["mp3", "flac", "wav"],
        "ffmpeg_ready": Path(ffmpeg_path).exists(),
        **auth_status,
    }


@app.post("/api/info")
async def get_video_info_post(payload: VideoInfoRequest) -> dict[str, object]:
    logger.info("Fetching video info (custom_cookies=%s)", bool(payload.cookies_txt and payload.cookies_txt.strip()))
    return await asyncio.to_thread(fetch_video_info, payload.url, payload.cookies_txt)


@app.get("/api/info")
async def get_video_info_get(url: str = Query(..., min_length=5, max_length=500)) -> dict[str, object]:
    logger.info("Fetching video info (GET)")
    return await asyncio.to_thread(fetch_video_info, url)


async def _stream_converted_file(converted: ConvertedAudio, chunk_size: int = 65536) -> AsyncIterator[bytes]:
    try:
        with converted.file_path.open("rb") as audio_file:
            while True:
                chunk = await asyncio.to_thread(audio_file.read, chunk_size)
                if not chunk:
                    break
                yield chunk
    finally:
        converted.cleanup()


@app.post("/api/download")
async def download_audio_post(payload: DownloadRequest) -> StreamingResponse:
    logger.info(
        "Starting audio conversion: format=%s quality=%s sample_rate=%s custom_cookies=%s",
        payload.format,
        payload.quality,
        payload.sample_rate,
        bool(payload.cookies_txt and payload.cookies_txt.strip()),
    )
    converted = await asyncio.to_thread(
        download_and_convert_audio,
        payload.url,
        payload.format,
        payload.quality,
        payload.sample_rate,
        payload.cookies_txt,
    )

    headers = {
        "Content-Disposition": build_content_disposition(converted.filename),
        "Content-Length": str(converted.file_size),
        "X-Audio-Format": payload.format,
        "Cache-Control": "no-store",
    }

    return StreamingResponse(
        _stream_converted_file(converted),
        media_type=converted.content_type,
        headers=headers,
    )


@app.get("/api/download")
async def download_audio_get(
    url: str = Query(..., min_length=5, max_length=500),
    format: AudioFormat = Query(default="mp3"),
    quality: str | None = Query(default=None),
    sample_rate: Literal["44100", "48000"] = Query(default="44100"),
) -> StreamingResponse:
    payload = DownloadRequest(url=url, format=format, quality=quality, sample_rate=sample_rate)
    return await download_audio_post(payload)
