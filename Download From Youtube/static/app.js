(() => {
  "use strict";

  const FORMAT_CONFIG = {
    mp3: {
      label: "Bitrate Audio",
      options: [
        { value: "320", label: "320 kbps — Kualitas Terbaik", short: "320 kbps" },
        { value: "256", label: "256 kbps — Kualitas Tinggi", short: "256 kbps" },
        { value: "192", label: "192 kbps — Seimbang", short: "192 kbps" },
        { value: "128", label: "128 kbps — Ukuran Ringkas", short: "128 kbps" },
      ],
      defaultQuality: "320",
    },
    flac: {
      label: "Tingkat Kompresi Lossless",
      options: [
        { value: "5", label: "Level 5 — Seimbang (Direkomendasikan)", short: "Lossless L5" },
        { value: "8", label: "Level 8 — Kompresi Maksimal", short: "Lossless L8" },
        { value: "0", label: "Level 0 — Konversi Tercepat", short: "Lossless L0" },
      ],
      defaultQuality: "5",
    },
    wav: {
      label: "Bit Depth PCM",
      options: [
        { value: "16", label: "16-bit PCM — Standar CD", short: "16-bit PCM" },
        { value: "24", label: "24-bit PCM — Studio Master", short: "24-bit PCM" },
      ],
      defaultQuality: "16",
    },
  };

  const HISTORY_KEY = "tubewave_history_v1";
  const THEME_KEY = "tubewave_theme_v1";
  const COOKIES_SESSION_KEY = "tubewave_cookies_session_v1";
  const MAX_HISTORY = 8;

  const state = {
    selectedFormat: "mp3",
    currentVideo: null,
    isFetchingInfo: false,
    isDownloading: false,
    serverCookiesConfigured: false,
    abortController: null,
    toastTimer: null,
  };

  // DOM Elements
  const $ = (id) => document.getElementById(id);
  const themeToggle = $("themeToggle");
  const urlForm = $("urlForm");
  const urlInput = $("youtubeUrl");
  const clearUrlBtn = $("clearUrlBtn");
  const pasteBtn = $("pasteBtn");
  const fetchInfoBtn = $("fetchInfoBtn");
  const errorBanner = $("errorBanner");
  const urlError = $("urlError");
  const errorHint = $("errorHint");
  const previewSkeleton = $("previewSkeleton");
  const videoPreview = $("videoPreview");
  const previewThumb = $("previewThumb");
  const previewDuration = $("previewDuration");
  const previewTitle = $("previewTitle");
  const previewChannel = $("previewChannel");
  const previewViews = $("previewViews");
  const previewDateWrap = $("previewDateWrap");
  const previewDate = $("previewDate");
  const previewLink = $("previewLink");
  const formatCards = Array.from(document.querySelectorAll(".format-card"));
  const qualityLabel = $("qualityLabel");
  const qualitySelect = $("qualitySelect");
  const sampleRateSelect = $("sampleRateSelect");
  const estimatedSize = $("estimatedSize");
  const progressPanel = $("progressPanel");
  const progressStatus = $("progressStatus");
  const progressPercent = $("progressPercent");
  const progressFill = $("progressFill");
  const progressDetail = $("progressDetail");
  const cancelDownloadBtn = $("cancelDownloadBtn");
  const downloadBtn = $("downloadBtn");
  const downloadBtnText = $("downloadBtnText");
  const historySection = $("historySection");
  const historyList = $("historyList");
  const clearHistoryBtn = $("clearHistoryBtn");
  const toastEl = $("toast");
  const authPanel = $("authPanel");
  const authStatusBadge = $("authStatusBadge");
  const cookiesFileInput = $("cookiesFileInput");
  const cookiesTextarea = $("cookiesTextarea");
  const clearCookiesBtn = $("clearCookiesBtn");
  const statusPillEl = document.querySelector(".status-pill");

  // Theme management
  function initTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    const preferred =
      saved || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.setAttribute("data-theme", preferred);
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    const next = current === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem(THEME_KEY, next);
  }

  // Toast helper
  function showToast(message, type = "default") {
    clearTimeout(state.toastTimer);
    toastEl.textContent = message;
    toastEl.className = "toast";
    if (type === "success") toastEl.classList.add("toast-success");
    state.toastTimer = setTimeout(() => {
      toastEl.classList.add("hidden");
    }, 3400);
  }

  // Error banner helpers
  function showError(message, hint = "") {
    urlError.textContent = message;
    if (hint) {
      errorHint.textContent = hint;
      errorHint.classList.remove("hidden");
    } else {
      errorHint.classList.add("hidden");
    }
    errorBanner.classList.remove("hidden");
  }

  function hideError() {
    errorBanner.classList.add("hidden");
    urlError.textContent = "";
    errorHint.textContent = "";
  }

  // Formatting utilities
  function isLikelyYouTubeUrl(value) {
    const trimmed = (value || "").trim();
    if (!trimmed) return false;
    return /^(https?:\/\/)?(www\.|m\.|music\.)?(youtube\.com\/(watch\?|shorts\/|embed\/|live\/)|youtu\.be\/[\w-]+)/i.test(
      trimmed
    );
  }

  function formatDuration(totalSeconds) {
    const secs = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = secs % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function formatViews(views) {
    if (typeof views !== "number" || Number.isNaN(views)) return "";
    if (views >= 1_000_000_000) return `${(views / 1_000_000_000).toFixed(1).replace(".", ",")} M tayangan`;
    if (views >= 1_000_000) return `${(views / 1_000_000).toFixed(1).replace(".", ",")} jt tayangan`;
    if (views >= 1_000) return `${(views / 1_000).toFixed(1).replace(".", ",")} rb tayangan`;
    return `${views} tayangan`;
  }

  function formatUploadDate(yyyymmdd) {
    if (!yyyymmdd || yyyymmdd.length !== 8) return "";
    const year = yyyymmdd.slice(0, 4);
    const monthIdx = parseInt(yyyymmdd.slice(4, 6), 10) - 1;
    const day = parseInt(yyyymmdd.slice(6, 8), 10);
    const months = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];
    if (monthIdx < 0 || monthIdx > 11) return "";
    return `${day} ${months[monthIdx]} ${year}`;
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function estimateFileSizeBytes(durationSec, format, quality, sampleRate) {
    if (!durationSec || durationSec <= 0) return 0;
    const sr = Number(sampleRate) || 44100;
    if (format === "mp3") {
      const kbps = Number(quality) || 320;
      return (kbps * 1000 / 8) * durationSec;
    }
    if (format === "wav") {
      const bitDepth = Number(quality) || 16;
      return sr * 2 * (bitDepth / 8) * durationSec;
    }
    // FLAC lossless typically compresses ~55-62% of 16-bit PCM size
    const raw16 = sr * 2 * 2 * durationSec;
    const ratio = quality === "8" ? 0.56 : quality === "0" ? 0.68 : 0.6;
    return raw16 * ratio;
  }

  function updateEstimatedSize() {
    if (!state.currentVideo || !state.currentVideo.duration) {
      estimatedSize.classList.add("hidden");
      return;
    }
    const bytes = estimateFileSizeBytes(
      state.currentVideo.duration,
      state.selectedFormat,
      qualitySelect.value,
      sampleRateSelect.value
    );
    estimatedSize.textContent = `Estimasi ukuran: ~${formatBytes(bytes)}`;
    estimatedSize.classList.remove("hidden");
  }

  function updateDownloadButtonLabel() {
    const fmt = state.selectedFormat.toUpperCase();
    const cfg = FORMAT_CONFIG[state.selectedFormat];
    const selectedOpt = cfg.options.find((o) => o.value === qualitySelect.value) || cfg.options[0];
    downloadBtnText.textContent = `Unduh Audio ${fmt} (${selectedOpt.short})`;
  }

  // Format selector
  function selectFormat(format) {
    if (!FORMAT_CONFIG[format]) return;
    state.selectedFormat = format;

    formatCards.forEach((card) => {
      const isActive = card.dataset.format === format;
      card.classList.toggle("active", isActive);
      card.setAttribute("aria-checked", String(isActive));
    });

    const cfg = FORMAT_CONFIG[format];
    qualityLabel.textContent = cfg.label;
    qualitySelect.innerHTML = "";
    cfg.options.forEach((opt) => {
      const el = document.createElement("option");
      el.value = opt.value;
      el.textContent = opt.label;
      if (opt.value === cfg.defaultQuality) el.selected = true;
      qualitySelect.appendChild(el);
    });

    updateDownloadButtonLabel();
    updateEstimatedSize();
  }

  // Optional session cookies helpers (stored only in browser sessionStorage, never on server)
  function getSessionCookies() {
    return (cookiesTextarea.value || "").trim();
  }

  function updateAuthStatusUI(requiresAuthNow = false) {
    const hasSession = getSessionCookies().length > 0;
    clearCookiesBtn.classList.toggle("hidden", !hasSession);
    authStatusBadge.classList.remove("badge-active", "badge-warn");

    if (hasSession) {
      authStatusBadge.textContent = "Cookies Sesi Aktif";
      authStatusBadge.classList.add("badge-active");
    } else if (state.serverCookiesConfigured) {
      authStatusBadge.textContent = "Cookies Server Aktif";
      authStatusBadge.classList.add("badge-active");
    } else if (requiresAuthNow) {
      authStatusBadge.textContent = "Perlu Cookies";
      authStatusBadge.classList.add("badge-warn");
      authPanel.open = true;
    } else {
      authStatusBadge.textContent = "Opsional";
    }
  }

  async function checkServerHealth() {
    try {
      const res = await fetch("/api/health");
      if (!res.ok) return;
      const data = await res.json();
      state.serverCookiesConfigured = Boolean(data.cookies_configured);
      updateAuthStatusUI();
    } catch {
      // Non-fatal
    }
  }

  // Render video preview
  function renderPreview(video) {
    state.currentVideo = video;
    previewThumb.src = video.thumbnail || "";
    previewThumb.alt = `Thumbnail: ${video.title}`;
    if (video.duration > 0) {
      previewDuration.textContent = formatDuration(video.duration);
      previewDuration.classList.remove("hidden");
    } else {
      previewDuration.classList.add("hidden");
    }
    previewTitle.textContent = video.title;
    previewChannel.textContent = video.channel || "YouTube";
    previewViews.textContent = formatViews(video.view_count) || (video.requires_auth ? "Pratinjau oEmbed" : "Audio Publik");
    previewLink.href = video.webpage_url || urlInput.value.trim();

    if (statusPillEl) {
      if (video.requires_auth) {
        statusPillEl.textContent = "Perlu Cookies Sesi";
        statusPillEl.classList.add("status-warn");
      } else {
        statusPillEl.textContent = "Siap Dikonversi";
        statusPillEl.classList.remove("status-warn");
      }
    }

    const dateStr = formatUploadDate(video.upload_date);
    if (dateStr) {
      previewDate.textContent = dateStr;
      previewDateWrap.classList.remove("hidden");
    } else {
      previewDateWrap.classList.add("hidden");
    }

    previewSkeleton.classList.add("hidden");
    videoPreview.classList.remove("hidden");
    updateEstimatedSize();

    if (video.requires_auth) {
      updateAuthStatusUI(true);
      showError(
        "Pratinjau berhasil dimuat, tetapi IP server ini memerlukan sesi login YouTube untuk mengunduh audio.",
        "Unggah file cookies.txt pada panel Pengaturan Sesi YouTube di bawah, atau atur variabel YT_COOKIES di Vercel."
      );
    }
  }

  // Fetch video metadata
  async function fetchVideoInfo(rawUrl) {
    const url = (rawUrl || urlInput.value).trim();
    hideError();

    if (!isLikelyYouTubeUrl(url)) {
      showError("Masukkan tautan video YouTube yang valid (contoh: https://www.youtube.com/watch?v=...).");
      urlInput.focus();
      return null;
    }

    state.isFetchingInfo = true;
    fetchInfoBtn.disabled = true;
    fetchInfoBtn.querySelector(".btn-label").textContent = "Memuat...";
    videoPreview.classList.add("hidden");
    previewSkeleton.classList.remove("hidden");

    try {
      const payload = { url };
      const cookiesTxt = getSessionCookies();
      if (cookiesTxt) payload.cookies_txt = cookiesTxt;

      const res = await fetch("/api/info", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw {
          message: data.detail || "Gagal mengambil informasi video.",
          hint: data.hint || "",
          code: data.code || "",
        };
      }

      renderPreview(data);
      return data;
    } catch (err) {
      previewSkeleton.classList.add("hidden");
      state.currentVideo = null;
      updateEstimatedSize();
      if (err.code === "YOUTUBE_AUTH_REQUIRED") {
        updateAuthStatusUI(true);
      }
      showError(
        err.message || "Tidak dapat terhubung ke server. Periksa koneksi internet Anda.",
        err.hint || ""
      );
      return null;
    } finally {
      state.isFetchingInfo = false;
      fetchInfoBtn.disabled = false;
      fetchInfoBtn.querySelector(".btn-label").textContent = "Ambil Info";
    }
  }

  // Parse filename from Content-Disposition header
  function extractFilename(headerValue, fallbackName) {
    if (!headerValue) return fallbackName;
    const utf8Match = headerValue.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
    if (utf8Match && utf8Match[1]) {
      try {
        return decodeURIComponent(utf8Match[1].trim());
      } catch {
        // Fallback below
      }
    }
    const asciiMatch = headerValue.match(/filename\s*=\s*"?([^";]+)"?/i);
    if (asciiMatch && asciiMatch[1]) {
      return asciiMatch[1].trim();
    }
    return fallbackName;
  }

  function setProgressUI({ visible, status, percentText, detail, percentValue = null }) {
    if (!visible) {
      progressPanel.classList.add("hidden");
      return;
    }
    progressPanel.classList.remove("hidden");
    if (status !== undefined) progressStatus.textContent = status;
    if (percentText !== undefined) progressPercent.textContent = percentText;
    if (detail !== undefined) progressDetail.textContent = detail;

    if (percentValue === null) {
      progressFill.classList.add("indeterminate");
      progressFill.style.width = "";
    } else {
      progressFill.classList.remove("indeterminate");
      progressFill.style.width = `${Math.min(100, Math.max(0, percentValue))}%`;
    }
  }

  // Main download flow
  async function startDownload() {
    if (state.isDownloading) return;

    const url = urlInput.value.trim();
    hideError();

    if (!isLikelyYouTubeUrl(url)) {
      showError("Tempel tautan video YouTube yang valid terlebih dahulu sebelum mengunduh.");
      urlInput.focus();
      return;
    }

    // Fetch metadata first if not loaded for this URL
    if (!state.currentVideo || (state.currentVideo.webpage_url !== url && !url.includes(state.currentVideo.id))) {
      const info = await fetchVideoInfo(url);
      if (!info) return;
    }

    const format = state.selectedFormat;
    const quality = qualitySelect.value;
    const sampleRate = sampleRateSelect.value;
    const fmtUpper = format.toUpperCase();

    state.isDownloading = true;
    state.abortController = new AbortController();
    downloadBtn.disabled = true;
    fetchInfoBtn.disabled = true;

    setProgressUI({
      visible: true,
      status: `Mengonversi audio ke ${fmtUpper}...`,
      percentText: "Memproses",
      detail: "Mengunduh stream terbaik dari YouTube dan memproses dengan FFmpeg...",
      percentValue: null,
    });

    try {
      const downloadPayload = {
        url,
        format,
        quality,
        sample_rate: sampleRate,
      };
      const cookiesTxt = getSessionCookies();
      if (cookiesTxt) downloadPayload.cookies_txt = cookiesTxt;

      const response = await fetch("/api/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(downloadPayload),
        signal: state.abortController.signal,
      });

      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw {
          message: errData.detail || `Gagal mengonversi audio (HTTP ${response.status}).`,
          hint: errData.hint || "",
          code: errData.code || "",
        };
      }

      const contentLength = Number(response.headers.get("Content-Length") || 0);
      const fallbackName = `${(state.currentVideo?.title || "youtube-audio").replace(/[\\/:*?"<>|]+/g, "")}.${format}`;
      const filename = extractFilename(response.headers.get("Content-Disposition"), fallbackName);

      let blob;
      if (response.body && response.body.getReader) {
        const reader = response.body.getReader();
        const chunks = [];
        let received = 0;

        setProgressUI({
          visible: true,
          status: `Mengunduh file ${fmtUpper}...`,
          percentText: contentLength ? "0%" : "0 KB",
          detail: contentLength
            ? `Menerima 0 KB dari ${formatBytes(contentLength)}`
            : "Menerima stream audio...",
          percentValue: contentLength ? 0 : null,
        });

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          chunks.push(value);
          received += value.byteLength;

          if (contentLength > 0) {
            const pct = Math.round((received / contentLength) * 100);
            setProgressUI({
              visible: true,
              status: `Mengunduh file ${fmtUpper}...`,
              percentText: `${pct}%`,
              detail: `Menerima ${formatBytes(received)} dari ${formatBytes(contentLength)}`,
              percentValue: pct,
            });
          } else {
            setProgressUI({
              visible: true,
              status: `Mengunduh file ${fmtUpper}...`,
              percentText: formatBytes(received),
              detail: `Data diterima: ${formatBytes(received)}`,
              percentValue: null,
            });
          }
        }
        blob = new Blob(chunks, { type: response.headers.get("Content-Type") || "application/octet-stream" });
      } else {
        blob = await response.blob();
      }

      // Trigger browser file save
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 15000);

      // Save to local history
      saveHistoryItem({
        url,
        title: state.currentVideo?.title || filename,
        thumbnail: state.currentVideo?.thumbnail || "",
        format: fmtUpper,
        qualityLabel:
          (FORMAT_CONFIG[format].options.find((o) => o.value === quality) || FORMAT_CONFIG[format].options[0])
            .short,
        size: formatBytes(blob.size),
        timestamp: Date.now(),
      });

      setProgressUI({
        visible: true,
        status: "Unduhan selesai!",
        percentText: "100%",
        detail: `${filename} (${formatBytes(blob.size)}) berhasil disimpan.`,
        percentValue: 100,
      });
      showToast(`Berhasil mengunduh ${fmtUpper} (${formatBytes(blob.size)})`, "success");

      setTimeout(() => {
        if (!state.isDownloading) setProgressUI({ visible: false });
      }, 4500);
    } catch (err) {
      if (err && err.name === "AbortError") {
        setProgressUI({ visible: false });
        showToast("Unduhan dibatalkan.");
      } else {
        setProgressUI({ visible: false });
        if (err && err.code === "YOUTUBE_AUTH_REQUIRED") {
          updateAuthStatusUI(true);
        }
        showError(
          err.message || "Terjadi kesalahan saat mengonversi atau mengunduh audio.",
          err.hint || ""
        );
      }
    } finally {
      state.isDownloading = false;
      state.abortController = null;
      downloadBtn.disabled = false;
      fetchInfoBtn.disabled = false;
    }
  }

  // History persistence
  function loadHistory() {
    try {
      const raw = localStorage.getItem(HISTORY_KEY);
      const items = JSON.parse(raw || "[]");
      return Array.isArray(items) ? items : [];
    } catch {
      return [];
    }
  }

  function saveHistoryItem(item) {
    const items = loadHistory().filter((x) => !(x.url === item.url && x.format === item.format));
    items.unshift(item);
    localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, MAX_HISTORY)));
    renderHistory();
  }

  function renderHistory() {
    const items = loadHistory();
    if (!items.length) {
      historySection.classList.add("hidden");
      historyList.innerHTML = "";
      return;
    }

    historySection.classList.remove("hidden");
    historyList.innerHTML = "";

    items.forEach((item) => {
      const li = document.createElement("li");
      li.className = "history-item";

      const left = document.createElement("div");
      left.className = "history-left";

      if (item.thumbnail) {
        const img = document.createElement("img");
        img.className = "history-thumb";
        img.src = item.thumbnail;
        img.alt = "";
        img.loading = "lazy";
        left.appendChild(img);
      }

      const info = document.createElement("div");
      info.className = "history-info";

      const title = document.createElement("p");
      title.className = "history-title";
      title.textContent = item.title;

      const meta = document.createElement("div");
      meta.className = "history-meta";

      const fmtTag = document.createElement("span");
      fmtTag.className = "history-format-tag";
      fmtTag.textContent = item.format;

      const detail = document.createElement("span");
      detail.textContent = `${item.qualityLabel} · ${item.size}`;

      meta.append(fmtTag, detail);
      info.append(title, meta);
      left.appendChild(info);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-load-btn";
      btn.textContent = "Muat Ulang";
      btn.addEventListener("click", () => {
        urlInput.value = item.url;
        syncClearButton();
        selectFormat(item.format.toLowerCase());
        window.scrollTo({ top: 0, behavior: "smooth" });
        fetchVideoInfo(item.url);
      });

      li.append(left, btn);
      historyList.appendChild(li);
    });
  }

  function syncClearButton() {
    clearUrlBtn.classList.toggle("hidden", urlInput.value.trim().length === 0);
  }

  // Event listeners
  themeToggle.addEventListener("click", toggleTheme);

  urlInput.addEventListener("input", () => {
    syncClearButton();
    hideError();
  });

  urlInput.addEventListener("paste", () => {
    setTimeout(() => {
      syncClearButton();
      const val = urlInput.value.trim();
      if (isLikelyYouTubeUrl(val) && !state.isFetchingInfo && !state.isDownloading) {
        fetchVideoInfo(val);
      }
    }, 30);
  });

  clearUrlBtn.addEventListener("click", () => {
    urlInput.value = "";
    syncClearButton();
    hideError();
    state.currentVideo = null;
    videoPreview.classList.add("hidden");
    updateEstimatedSize();
    urlInput.focus();
  });

  pasteBtn.addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (!text.trim()) {
        showToast("Clipboard kosong.");
        return;
      }
      urlInput.value = text.trim();
      syncClearButton();
      hideError();
      if (isLikelyYouTubeUrl(urlInput.value)) {
        fetchVideoInfo(urlInput.value);
      } else {
        urlInput.focus();
        showToast("Teks ditempel. Pastikan merupakan tautan video YouTube.");
      }
    } catch {
      urlInput.focus();
      showToast("Tekan Ctrl+V untuk menempel tautan YouTube.");
    }
  });

  urlForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!state.isFetchingInfo && !state.isDownloading) {
      fetchVideoInfo(urlInput.value);
    }
  });

  formatCards.forEach((card) => {
    card.addEventListener("click", () => {
      if (!state.isDownloading) selectFormat(card.dataset.format);
    });
  });

  qualitySelect.addEventListener("change", () => {
    updateDownloadButtonLabel();
    updateEstimatedSize();
  });

  sampleRateSelect.addEventListener("change", () => {
    updateEstimatedSize();
  });

  downloadBtn.addEventListener("click", startDownload);

  cancelDownloadBtn.addEventListener("click", () => {
    if (state.abortController) {
      state.abortController.abort();
    }
  });

  clearHistoryBtn.addEventListener("click", () => {
    localStorage.removeItem(HISTORY_KEY);
    renderHistory();
    showToast("Riwayat unduhan dibersihkan.");
  });

  cookiesTextarea.addEventListener("input", () => {
    const val = cookiesTextarea.value.trim();
    if (val) {
      sessionStorage.setItem(COOKIES_SESSION_KEY, val);
    } else {
      sessionStorage.removeItem(COOKIES_SESSION_KEY);
    }
    updateAuthStatusUI();
  });

  cookiesFileInput.addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    try {
      const text = await file.text();
      cookiesTextarea.value = text.trim();
      if (cookiesTextarea.value) {
        sessionStorage.setItem(COOKIES_SESSION_KEY, cookiesTextarea.value);
        updateAuthStatusUI();
        hideError();
        showToast("File cookies.txt dimuat untuk sesi ini.", "success");
      }
    } catch {
      showToast("Gagal membaca file cookies.txt.");
    } finally {
      cookiesFileInput.value = "";
    }
  });

  clearCookiesBtn.addEventListener("click", () => {
    cookiesTextarea.value = "";
    sessionStorage.removeItem(COOKIES_SESSION_KEY);
    updateAuthStatusUI();
    showToast("Cookies sesi dihapus.");
  });

  // Boot
  initTheme();
  selectFormat("mp3");
  renderHistory();
  syncClearButton();
  const savedSessionCookies = sessionStorage.getItem(COOKIES_SESSION_KEY);
  if (savedSessionCookies) {
    cookiesTextarea.value = savedSessionCookies;
  }
  updateAuthStatusUI();
  checkServerHealth();
})();
