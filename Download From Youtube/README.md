# TubeWave — YouTube to MP3, FLAC & WAV Downloader

Website modern dan responsif untuk mengunduh audio dari video YouTube ke format **MP3**, **FLAC (Lossless)**, dan **WAV (Studio PCM)**, dibangun dengan **FastAPI + yt-dlp + FFmpeg** dan siap langsung di-deploy ke **Vercel**.

## Fitur Utama

- **3 Format Audio Lengkap**
  - **MP3** (`libmp3lame`) — Pilihan bitrate `128 / 192 / 256 / 320 kbps` + tag ID3 (judul & artis).
  - **FLAC** (`flac`) — Audio lossless dengan level kompresi `0 / 5 / 8` + metadata.
  - **WAV** (`pcm_s16le` / `pcm_s24le`) — Audio PCM murni `16-bit` atau `24-bit` siap edit di DAW.
- **Pilihan Sample Rate** — `44.1 kHz` (standar CD) atau `48.0 kHz` (standar studio/video).
- **UI/UX Responsif & Rapi** — Mendukung desktop, tablet, dan mobile, dilengkapi tema **Terang / Gelap**, pratinjau thumbnail & durasi video, estimasi ukuran file, progress bar streaming real-time, tombol batal, dan riwayat unduhan lokal.
- **Siap Deploy ke Vercel** — Menggunakan entrypoint standar FastAPI (`app/main.py`), Vercel Fluid Compute (`maxDuration: 300`), static FFmpeg otomatis via `imageio-ffmpeg`, dan `StreamingResponse` (melewati batas payload buffer 4,5 MB).

## Struktur Proyek

```text
├── app/
│   ├── __init__.py
│   ├── main.py          # Entrypoint FastAPI (terdeteksi otomatis oleh Vercel)
│   └── downloader.py    # Validasi URL, ekstraksi metadata, konversi FFmpeg & pembersihan /tmp
├── static/
│   ├── index.html       # Halaman utama semantik & aksesibel
│   ├── styles.css       # Desain responsif dengan dukungan Light/Dark mode
│   └── app.js           # Interaksi UI, estimasi ukuran, streaming download & riwayat lokal
├── requirements.txt     # Dependensi Python (termasuk yt-dlp & imageio-ffmpeg)
├── vercel.json          # Konfigurasi Vercel Fluid Compute
├── .vercelignore        # Mengecualikan .venv dan file sementara saat deploy
└── run.py               # Launcher pengembangan lokal
```

## Menjalankan Secara Lokal

```bash
# 1. Buat & aktifkan virtual environment
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate

# 2. Pasang dependensi
pip install -r requirements.txt

# 3. Jalankan server lokal
python run.py
```

Buka browser di `http://127.0.0.1:8000`.

## Deploy ke Vercel

### Opsi 1 — Melalui Dashboard Vercel (GitHub / GitLab / Bitbucket)
1. Push repositori ini ke GitHub.
2. Buka [vercel.com/new](https://vercel.com/new) dan impor repositori Anda.
3. Biarkan pengaturan build default — Vercel otomatis mendeteksi aplikasi FastAPI di `app/main.py` dan memasang paket dari `requirements.txt`.
4. Klik **Deploy**.

### Opsi 2 — Melalui Vercel CLI
```bash
npm i -g vercel
vercel --prod
```

## Environment Variables (Opsional & Solusi Verifikasi Akun di Vercel)

IP datacenter cloud (seperti Vercel/AWS) sering diminta YouTube untuk masuk ke akun guna verifikasi. TubeWave mendukung autentikasi resmi menggunakan cookies sesi YouTube Anda:

Atur di **Vercel Project Settings → Environment Variables** (lalu klik **Redeploy**):

| Variabel | Default | Keterangan |
|---|---|---|
| `YT_COOKIES` | *(kosong)* | **Paling mudah:** Tempel langsung isi file `cookies.txt` (format Netscape) dari akun YouTube sekunder Anda. |
| `YT_COOKIES_BASE64` | *(kosong)* | Alternatif `cookies.txt` yang di-encode ke Base64. |
| `YT_PROXY` | *(kosong)* | URL proxy HTTP/SOCKS5 opsional untuk `yt-dlp`. |
| `MAX_DURATION_SECONDS` | `1800` (30 menit) | Batas maksimal durasi video yang dapat dikonversi. |

> **Alternatif tanpa ubah Vercel:** Anda juga bisa membuka panel **Pengaturan Sesi YouTube (Cloud / Vercel)** langsung di halaman website untuk mengunggah file `cookies.txt` secara sementara (tidak disimpan di server).
> **Tips keamanan:** Gunakan akun YouTube sekunder (bukan akun Google utama Anda) saat mengekspor `cookies.txt` untuk server cloud.

### Cara memeriksa status konfigurasi di Vercel
Buka `https://<domain-vercel-anda>.vercel.app/api/health` — pastikan `"cookies_configured": true` dan `"ffmpeg_ready": true`.

### Cara membuat `YT_COOKIES_BASE64` (opsional)
```powershell
# PowerShell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("cookies.txt"))
```
```bash
# macOS / Linux
base64 -w 0 cookies.txt
```

## Catatan Penggunaan

Gunakan aplikasi ini hanya untuk mengunduh audio dari video yang bebas hak cipta atau konten yang Anda miliki hak/izinnya.
