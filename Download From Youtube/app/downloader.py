"""YouTube metadata extraction and FFmpeg audio conversion helpers."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, quote, urlparse

import imageio_ffmpeg
import yt_dlp

logger = logging.getLogger("tubewave.downloader")

# Ensure serverless read-only filesystems (e.g. Vercel) use writable /tmp for Deno & yt-dlp caches
_TMP_BASE = Path(tempfile.gettempdir())
os.environ.setdefault("DENO_DIR", str(_TMP_BASE / "tubewave_deno"))
os.environ.setdefault("XDG_CACHE_HOME", str(_TMP_BASE / "tubewave_cache"))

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
MAX_COOKIES_CHARS = 250_000


class DownloadError(Exception):
    """Domain error with an HTTP status code and user-friendly Indonesian message."""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        hint: str | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.hint = hint
        self.code = code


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


def get_js_runtime() -> tuple[str, str] | None:
    """Locate a bundled JS runtime inside site-packages (nodejs-wheel) or system PATH."""
    try:
        import nodejs_wheel  # type: ignore[import-not-found]

        pkg_root = Path(nodejs_wheel.__file__).resolve().parent
        bin_dir = pkg_root if os.name == "nt" else pkg_root / "bin"
        exe_name = "node.exe" if os.name == "nt" else "node"
        node_path = bin_dir / exe_name
        if node_path.is_file():
            return ("node", str(node_path))
    except Exception as exc:  # noqa: BLE001
        logger.debug("nodejs_wheel lookup failed: %s", exc)

    try:
        import deno  # type: ignore[import-not-found]

        bin_path = deno.find_deno_bin()
        if bin_path and Path(bin_path).is_file():
            return ("deno", str(bin_path))
    except Exception as exc:  # noqa: BLE001
        logger.debug("deno lookup failed: %s", exc)

    for name in ("deno", "node"):
        found = shutil.which(name)
        if found:
            return (name, found)

    return None


def get_auth_status() -> dict[str, object]:
    """Report whether server-side cookies, proxy, and JS runtime are configured."""
    has_raw = bool(os.getenv("YT_COOKIES", "").strip())
    has_b64 = bool(os.getenv("YT_COOKIES_BASE64", "").strip())
    has_proxy = bool(os.getenv("YT_PROXY", "").strip())
    js_rt = get_js_runtime()
    return {
        "cookies_configured": has_raw or has_b64,
        "proxy_configured": has_proxy,
        "js_runtime": js_rt[0] if js_rt else None,
        "js_runtime_ready": bool(js_rt),
    }


def extract_video_id(url: str) -> str:
    """Extract the 11-char YouTube video ID when present."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host in ("youtu.be", "www.youtu.be"):
        return parsed.path.strip("/").split("/")[0]
    if parsed.path == "/watch":
        return parse_qs(parsed.query).get("v", [""])[0]
    for prefix in ("/shorts/", "/embed/", "/live/", "/v/"):
        if parsed.path.startswith(prefix):
            return parsed.path[len(prefix) :].split("/")[0]
    return ""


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


def _normalize_cookie_text(raw_text: str) -> str:
    """Normalize Netscape cookies.txt pasted into env vars or form fields."""
    text = raw_text.strip()
    # Support single-line env vars where newlines were escaped as literal \n
    if "\n" not in text and "\\n" in text:
        text = text.replace("\\r\\n", "\n").replace("\\n", "\n")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text and not text.startswith("# Netscape HTTP Cookie File") and not text.startswith("# HTTP Cookie File"):
        text = "# Netscape HTTP Cookie File\n" + text
    return text + "\n"


def _write_optional_cookies(temp_dir: Path, request_cookies_txt: str | None = None) -> str | None:
    """Write per-request or env-configured Netscape cookies into an isolated temp file."""
    if request_cookies_txt and request_cookies_txt.strip():
        if len(request_cookies_txt) > MAX_COOKIES_CHARS:
            raise DownloadError("Ukuran teks cookies terlalu besar.", status_code=400)
        cookie_path = temp_dir / "cookies.txt"
        cookie_path.write_text(_normalize_cookie_text(request_cookies_txt), encoding="utf-8")
        return str(cookie_path)

    cookies_raw = os.getenv("YT_COOKIES", "").strip()
    if cookies_raw:
        try:
            cookie_path = temp_dir / "cookies.txt"
            cookie_path.write_text(_normalize_cookie_text(cookies_raw), encoding="utf-8")
            return str(cookie_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to write YT_COOKIES: %s", exc)

    cookies_b64 = os.getenv("YT_COOKIES_BASE64", "").strip()
    if cookies_b64:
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
        "cachedir": str(_TMP_BASE / "tubewave_ytdlp_cache"),
        "ffmpeg_location": get_ffmpeg_path(),
    }
    js_rt = get_js_runtime()
    if js_rt:
        rt_name, rt_path = js_rt
        opts["js_runtimes"] = {rt_name: {"path": rt_path}}
    if cookie_file:
        opts["cookiefile"] = cookie_file
    proxy = os.getenv("YT_PROXY", "").strip()
    if proxy:
        opts["proxy"] = proxy
    return opts


def _is_auth_required_error(exc: Exception) -> bool:
    lower = str(exc).lower()
    return (
        "sign in to confirm" in lower
        or "not a bot" in lower
        or "confirm your age" in lower
        or "cookies" in lower and "authentication" in lower
    )


def _translate_ytdlp_error(exc: Exception, had_cookies: bool = False) -> DownloadError:
    raw = str(exc)
    lower = raw.lower()
    if _is_auth_required_error(exc):
        if had_cookies:
            hint = (
                "Cookies yang digunakan mungkin sudah kedaluwarsa atau belum login ke YouTube. "
                "Ekspor ulang cookies.txt terbaru dari browser lalu perbarui YT_COOKIES di Vercel "
                "atau masukkan di panel Pengaturan Sesi YouTube."
            )
        else:
            hint = (
                "YouTube mewajibkan sesi login pada IP server cloud (Vercel). "
                "Buka panel 'Pengaturan Sesi YouTube' di bawah untuk mengunggah cookies.txt Anda, "
                "atau tambahkan environment variable YT_COOKIES / YT_COOKIES_BASE64 di Vercel."
            )
        return DownloadError(
            "YouTube meminta verifikasi akun pada IP server saat ini.",
            status_code=403,
            hint=hint,
            code="YOUTUBE_AUTH_REQUIRED",
        )
    if "private video" in lower:
        return DownloadError("Video ini bersifat pribadi (private) dan tidak dapat diakses.", status_code=403)
    if "requested format is not available" in lower or "only images are available" in lower:
        logger.error("yt-dlp format unavailable: %s", raw)
        return DownloadError(
            "Stream audio tidak dapat diekstrak dari YouTube saat ini.",
            status_code=502,
            hint=(
                "Pastikan server memiliki runtime Deno (yt-dlp[default,deno]) dan cookies sesi "
                "YouTube yang masih aktif jika berjalan di Vercel."
            ),
        )
    if (
        "video unavailable" in lower
        or "this video is not available" in lower
        or "has been removed" in lower
        or "removed by the uploader" in lower
        or "not available in your country" in lower
    ):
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


def _fetch_oembed_fallback(url: str) -> dict[str, Any] | None:
    """Use YouTube's official public oEmbed endpoint when yt-dlp requires login on cloud IPs."""
    oembed_url = f"https://www.youtube.com/oembed?url={quote(url, safe='')}&format=json"
    req = urllib.request.Request(oembed_url, headers={"User-Agent": "TubeWave/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        video_id = extract_video_id(url)
        return {
            "id": video_id,
            "title": data.get("title") or "YouTube Video",
            "channel": data.get("author_name") or "YouTube",
            "duration": 0,
            "thumbnail": data.get("thumbnail_url")
            or (f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg" if video_id else ""),
            "view_count": None,
            "upload_date": None,
            "webpage_url": url,
            "max_duration_seconds": MAX_DURATION_SECONDS,
            "requires_auth": True,
        }
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        logger.warning("oEmbed fallback failed: %s", exc)
        return None


def fetch_video_info(raw_url: str, cookies_txt: str | None = None) -> dict[str, Any]:
    """Fetch YouTube video metadata without downloading the media file."""
    url = validate_youtube_url(raw_url)
    temp_dir = Path(tempfile.mkdtemp(prefix="ytinfo_"))
    cookie_file: str | None = None
    try:
        cookie_file = _write_optional_cookies(temp_dir, cookies_txt)
        opts = _base_ydl_opts(cookie_file)
        opts["skip_download"] = True
        opts["format"] = "bestaudio/best"
        opts["ignore_no_formats_error"] = True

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
            "requires_auth": False,
        }
    except DownloadError:
        raise
    except Exception as exc:  # noqa: BLE001
        if _is_auth_required_error(exc):
            oembed_info = _fetch_oembed_fallback(url)
            if oembed_info is not None:
                return oembed_info
        raise _translate_ytdlp_error(exc, had_cookies=bool(cookie_file)) from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def download_and_convert_audio(
    raw_url: str,
    audio_format: AudioFormat,
    quality: str | None = None,
    sample_rate: str = "44100",
    cookies_txt: str | None = None,
) -> ConvertedAudio:
    """Download best audio stream from YouTube and transcode to MP3, FLAC, or WAV."""
    url = validate_youtube_url(raw_url)
    fmt = audio_format.lower()
    if fmt not in ("mp3", "flac", "wav"):
        raise DownloadError("Format audio harus mp3, flac, atau wav.", status_code=400)

    if sample_rate not in VALID_SAMPLE_RATES:
        sample_rate = "44100"

    temp_dir = Path(tempfile.mkdtemp(prefix="ytaudio_"))
    cookie_file: str | None = None
    try:
        cookie_file = _write_optional_cookies(temp_dir, cookies_txt)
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
        raise _translate_ytdlp_error(exc, had_cookies=bool(cookie_file)) from exc
