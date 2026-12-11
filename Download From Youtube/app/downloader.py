"""YouTube metadata extraction and FFmpeg audio conversion helpers."""

from __future__ import annotations

import base64
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlparse

import imageio_ffmpeg
import yt_dlp

logger = logging.getLogger("tubewave.downloader")

AudioFormat = Literal["mp3", "flac", "wav"]

ALLOWED_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}

VALID_MP3_BITRATES = {"128", "192", "256", "320"}
VALID_FLAC_LEVELS = {"0", "5", "8"}
VALID_WAV_DEPTHS = {"16", "24"}
VALID_SAMPLE_RATES = {"44100", "48000"}

MAX_DURATION_SECONDS = int(os.getenv("MAX_DURATION_SECONDS", "1800"))


class DownloadError(Exception):
    """Domain error with an HTTP status code and user-friendly Indonesian message."""

    def __init__(self, message: str, status_code: int = 400, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.hint = hint


@dataclass
class ConvertedAudio:
    """Represents a converted audio file inside a temporary directory."""

    temp_dir: Path
    file_path: Path
    filename: str
    content_type: str
    file_size: int
    title: str
    artist: str

    def cleanup(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)


def get_ffmpeg_path() -> str:
    """Return the bundled static FFmpeg executable path from imageio-ffmpeg."""
    return imageio_ffmpeg.get_ffmpeg_exe()


def validate_youtube_url(raw_url: str) -> str:
    """Validate and normalize a YouTube URL to prevent SSRF or invalid inputs."""
    url = raw_url.strip()
    if not url:
        raise DownloadError("URL YouTube tidak boleh kosong.", status_code=400)

    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"https://{url}"

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()

    if parsed.scheme not in ("http", "https") or host not in ALLOWED_YOUTUBE_HOSTS:
        raise DownloadError(
            "URL tidak valid. Masukkan tautan video dari YouTube (youtube.com atau youtu.be).",
            status_code=400,
        )

    if host in ("youtu.be", "www.youtu.be"):
        video_id = parsed.path.strip("/").split("/")[0]
        if not video_id:
            raise DownloadError("ID video YouTube tidak ditemukan pada tautan.", status_code=400)
    else:
        path = parsed.path or ""
        valid_paths = ("/watch", "/shorts/", "/embed/", "/live/", "/v/")
        if not (path == "/watch" or any(path.startswith(p) for p in valid_paths[1:])):
            raise DownloadError(
                "Tautan harus mengarah ke sebuah video YouTube, bukan halaman channel atau beranda.",
                status_code=400,
            )

    return url


def sanitize_filename(name: str, max_length: int = 100) -> str:
    """Create a filesystem- and HTTP-header-safe filename base."""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", name or "audio")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "youtube-audio"
    return cleaned[:max_length].rstrip(" .")


def build_content_disposition(filename: str) -> str:
    """Build RFC 5987 Content-Disposition header with ASCII fallback and UTF-8 filename*."""
    ascii_name = filename.encode("ascii", "ignore").decode("ascii").strip()
    if not ascii_name or ascii_name.startswith("."):
        ext = Path(filename).suffix or ".audio"
        ascii_name = f"youtube-audio{ext}"
    ascii_name = ascii_name.replace('"', "")
    utf8_quoted = quote(filename, safe="")
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_quoted}'


def _write_optional_cookies(temp_dir: Path) -> str | None:
    """Decode optional YT_COOKIES_BASE64 env var into a temporary Netscape cookie file."""
    cookies_b64 = os.getenv("YT_COOKIES_BASE64", "").strip()
    if not cookies_b64:
        return None
    try:
        cookie_bytes = base64.b64decode(cookies_b64)
        cookie_path = temp_dir / "cookies.txt"
        cookie_path.write_bytes(cookie_bytes)
        return str(cookie_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to decode YT_COOKIES_BASE64: %s", exc)
        return None


def _base_ydl_opts(cookie_file: str | None = None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "nocheckcertificate": True,
        "geo_bypass": True,
        "socket_timeout": 30,
        "retries": 2,
        "extractor_retries": 2,
    }
    if cookie_file:
        opts["cookiefile"] = cookie_file
    proxy = os.getenv("YT_PROXY", "").strip()
    if proxy:
        opts["proxy"] = proxy
    return opts


def _translate_ytdlp_error(exc: Exception) -> DownloadError:
    raw = str(exc)
    lower = raw.lower()
    if "sign in to confirm" in lower or "not a bot" in lower or "confirm your age" in lower:
        return DownloadError(
            "YouTube meminta verifikasi bot atau login untuk video ini.",
            status_code=403,
            hint=(
                "Jika aplikasi berjalan di server cloud (seperti Vercel), tambahkan environment "
                "variable YT_COOKIES_BASE64 berisi cookies YouTube (format Netscape, base64)."
            ),
        )
    if "private video" in lower:
        return DownloadError("Video ini bersifat pribadi (private) dan tidak dapat diakses.", status_code=403)
    if "video unavailable" in lower or "not available" in lower or "removed" in lower:
        return DownloadError("Video tidak tersedia, telah dihapus, atau dibatasi wilayahnya.", status_code=404)
    if "is live" in lower or "live event" in lower:
        return DownloadError("Siaran langsung (Live Stream) tidak didukung untuk konversi audio.", status_code=400)
    logger.error("yt-dlp error: %s", raw)
    return DownloadError(
        "Gagal memproses video YouTube. Pastikan tautan benar dan video dapat diakses secara publik.",
        status_code=502,
    )


def _pick_thumbnail(info: dict[str, Any]) -> str:
    thumb = info.get("thumbnail")
    if isinstance(thumb, str) and thumb.startswith("http"):
        return thumb
    thumbnails = info.get("thumbnails") or []
    for item in reversed(thumbnails):
        url = item.get("url")
        if isinstance(url, str) and url.startswith("http"):
            return url
    return ""


def fetch_video_info(raw_url: str) -> dict[str, Any]:
    """Fetch YouTube video metadata without downloading the media file."""
    url = validate_youtube_url(raw_url)
    temp_dir = Path(tempfile.mkdtemp(prefix="ytinfo_"))
    try:
        cookie_file = _write_optional_cookies(temp_dir)
        opts = _base_ydl_opts(cookie_file)
        opts["skip_download"] = True

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        if not info:
            raise DownloadError("Metadata video tidak ditemukan.", status_code=404)

        if info.get("is_live"):
            raise DownloadError(
                "Video ini sedang live streaming. Tunggu hingga siaran selesai sebelum mengunduh.",
                status_code=400,
            )

        duration = int(info.get("duration") or 0)
        if duration > MAX_DURATION_SECONDS:
            max_min = MAX_DURATION_SECONDS // 60
            raise DownloadError(
                f"Durasi video melebihi batas maksimal ({max_min} menit).",
                status_code=400,
            )

        return {
            "id": info.get("id", ""),
            "title": info.get("title") or "Untitled Video",
            "channel": info.get("uploader") or info.get("channel") or "YouTube",
            "duration": duration,
            "thumbnail": _pick_thumbnail(info),
            "view_count": info.get("view_count"),
            "upload_date": info.get("upload_date"),
            "webpage_url": info.get("webpage_url") or url,
            "max_duration_seconds": MAX_DURATION_SECONDS,
        }
    except DownloadError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _translate_ytdlp_error(exc) from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def download_and_convert_audio(
    raw_url: str,
    audio_format: AudioFormat,
    quality: str | None = None,
    sample_rate: str = "44100",
) -> ConvertedAudio:
    """Download best audio stream from YouTube and transcode to MP3, FLAC, or WAV."""
    url = validate_youtube_url(raw_url)
    fmt = audio_format.lower()
    if fmt not in ("mp3", "flac", "wav"):
        raise DownloadError("Format audio harus mp3, flac, atau wav.", status_code=400)

    if sample_rate not in VALID_SAMPLE_RATES:
        sample_rate = "44100"

    temp_dir = Path(tempfile.mkdtemp(prefix="ytaudio_"))
    try:
        cookie_file = _write_optional_cookies(temp_dir)
        source_template = str(temp_dir / "source.%(ext)s")

        opts = _base_ydl_opts(cookie_file)
        opts.update(
            {
                "format": "bestaudio/best",
                "outtmpl": source_template,
                "prefer_ffmpeg": True,
                "ffmpeg_location": get_ffmpeg_path(),
            }
        )

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                raise DownloadError("Video tidak ditemukan.", status_code=404)
            if info.get("is_live"):
                raise DownloadError(
                    "Siaran langsung (Live Stream) tidak didukung untuk konversi audio.",
                    status_code=400,
                )
            duration = int(info.get("duration") or 0)
            if duration > MAX_DURATION_SECONDS:
                max_min = MAX_DURATION_SECONDS // 60
                raise DownloadError(
                    f"Durasi video melebihi batas maksimal ({max_min} menit).",
                    status_code=400,
                )

            info = ydl.extract_info(url, download=True)
            downloaded_path = Path(ydl.prepare_filename(info))

        if not downloaded_path.exists():
            candidates = [p for p in temp_dir.glob("source.*") if p.is_file()]
            if not candidates:
                raise DownloadError("File audio sumber gagal diunduh dari YouTube.", status_code=502)
            downloaded_path = candidates[0]

        title = str(info.get("title") or "YouTube Audio")
        artist = str(info.get("uploader") or info.get("channel") or "YouTube")
        safe_base = sanitize_filename(title)

        output_path = temp_dir / f"output.{fmt}"
        ffmpeg_exe = get_ffmpeg_path()

        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(downloaded_path),
            "-vn",
            "-ar",
            sample_rate,
            "-ac",
            "2",
            "-metadata",
            f"title={title}",
            "-metadata",
            f"artist={artist}",
        ]

        if fmt == "mp3":
            bitrate = quality if quality in VALID_MP3_BITRATES else "320"
            cmd.extend(["-c:a", "libmp3lame", "-b:a", f"{bitrate}k", "-id3v2_version", "3"])
            content_type = "audio/mpeg"
            final_filename = f"{safe_base}.mp3"
        elif fmt == "flac":
            level = quality if quality in VALID_FLAC_LEVELS else "5"
            cmd.extend(["-c:a", "flac", "-compression_level", level])
            content_type = "audio/flac"
            final_filename = f"{safe_base}.flac"
        else:
            depth = quality if quality in VALID_WAV_DEPTHS else "16"
            codec = "pcm_s24le" if depth == "24" else "pcm_s16le"
            cmd.extend(["-c:a", codec])
            content_type = "audio/wav"
            final_filename = f"{safe_base}.wav"

        cmd.append(str(output_path))

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240, check=False)
        if proc.returncode != 0 or not output_path.exists():
            logger.error("FFmpeg failed (rc=%s): %s", proc.returncode, proc.stderr)
            raise DownloadError("Konversi audio dengan FFmpeg gagal diproses.", status_code=500)

        # Remove source file immediately to minimize /tmp usage while streaming output
        try:
            downloaded_path.unlink(missing_ok=True)
        except OSError:
            pass

        file_size = output_path.stat().st_size
        return ConvertedAudio(
            temp_dir=temp_dir,
            file_path=output_path,
            filename=final_filename,
            content_type=content_type,
            file_size=file_size,
            title=title,
            artist=artist,
        )
    except DownloadError:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise DownloadError("Waktu konversi habis. Coba video dengan durasi lebih pendek.", status_code=504) from exc
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise _translate_ytdlp_error(exc) from exc
