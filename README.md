# J.A.R.V.I.S. v2.0 — Personal AI Assistant (Windows + Android)

Asisten AI suara dua arah bergaya J.A.R.V.I.S. untuk **PC Windows** dan **HP Android**, dengan **2 mode pilihan** (Free Tier Gemini Live API **Rp 0** atau **Antigravity MCP Mode — 0 API Key**), wake word **100% offline tanpa beep (Silero VAD + Sherpa-ONNX)**, kontrol penuh OS via **Windows UIA + WinRT OCR / Android Accessibility**, **Batch Actions**, **VisionGate + Ruler 0–1000**, dan **LAN Bridge** dua arah.

---

## 1. Pilih Mode AI (Keduanya Bisa Gratis Rp 0)

| Mode | Kebutuhan | Kelebihan |
|---|---|---|
| **Gemini Live API (Default)** | API Key **Free Tier Rp 0** dari [Google AI Studio](https://aistudio.google.com/api-keys) *(tidak perlu deposit Prepay Rp 500rb)* | Suara 2 arah ultra-cepat (`gemini-live-1`, `v1beta`), Android bisa berdiri sendiri tanpa menyalakan laptop |
| **Antigravity MCP Mode (0 API Key)** | **Tanpa API Key!** Pakai kuota **Google Antigravity** langsung via MCP Server standar (`http://127.0.0.1:18795/mcp`) | Memakai kuota langganan Antigravity kamu, bisa kontrol **Windows + Android sekaligus** (HP relay via LAN Bridge + TTS) |

---

## 2. Apa yang Baru di v2.0.0

1. **Offline Zero-Beep Voice Engine (Silero VAD + Sherpa-ONNX):**
   - **Android:** `silero_vad.onnx` + Keyword Spotter `"Jarvis"` sudah tertanam langsung di APK (~5.8 MB). Tidak ada lagi bunyi beep `SpeechRecognizer` saat Standby, 0 kuota API saat diam, dan suara perintah setelah `"Jarvis"` langsung dialirkan ke Gemini Live dalam satu tarikan napas!
   - **Windows & Android (Opsional):** Pack STT 8 bahasa (**Bahasa Indonesia + Inggris**, Streaming Zipformer + Smart EOU 300ms + 250ms pre-roll) 100% offline untuk mode Antigravity MCP (`download_models.py` di Windows / 1 klik di Settings Android).
2. **Batch Actions + VisionGate + Ruler 0–1000 (Windows & Android):**
   - Multi-step UI (misal: buka app → tunggu → klik teks → ketik → Enter) digabung dalam **1 tool call `batch_actions`**.
   - Screenshot otomatis diberi **penggaris koordinat `0–1000`** + **VisionGate** (skip frame identik & 1:1 dirty crop) agar klik jauh lebih akurat dan hemat token.
3. **Windows Native UIA + Offline WinRT OCR + HumanOverrideGuard + Neon Overlay:**
   - Cari dan klik tombol Windows tanpa screenshot lewat **`IUIAutomation`** (`find_ui_elements`) dan **WinRT OCR** offline (`ocr_screen`, `click_text`).
   - **HumanOverrideGuard (<0.1ms):** begitu tanganmu menggerakkan mouse `>48px` atau menekan **`ESC`**, J.A.R.V.I.S. langsung berhenti otomatis dan menyerahkan kontrol!
   - **Neon Action Highlight Overlay:** lingkaran target click-through menyala tiap kali AI mengklik sesuatu di layar.
4. **Official Standard Antigravity MCP Server (`jarvis_mcp.py`) — 0 API Key:**
   - Berjalan otomatis di dalam J.A.R.V.I.S. Desktop (`http://127.0.0.1:18795/mcp`) dengan 6 tool ringkas: `jarvis_wait_inbox`, `jarvis_reply`, `jarvis_see`, `jarvis_find`, `jarvis_act`, `jarvis_android`.

---

## 3. Install & Jalankan di Laptop Windows (`desktop/`)

1. Pastikan **Python 3.11+** terinstall di Windows (centang *Add Python to PATH*).
2. Masuk ke folder `desktop/`, double-click **`setup_windows.bat`** (cukup sekali).
3. *(Opsional, disarankan)* Install model suara offline Bahasa Indonesia + Inggris (0 beep, 0 cloud STT):
   ```bat
   .venv\Scripts\python.exe download_models.py
   ```
4. Jalankan **`run_jarvis.bat`**.
5. Buka **Settings**:
   - **Jika pakai Gemini Live API:** pilih `Gemini Live API`, tempel Free Tier API Key (`AIza...`), klik **Save** → klik **START STANDBY ('JARVIS')**.
   - **Jika pakai Antigravity MCP (0 API Key):**
     1. Double-click **`register_antigravity_mcp.bat`** sekali, lalu restart Google Antigravity.
     2. Di J.A.R.V.I.S. Settings, pilih **Antigravity MCP Mode (0 API Key)** → **Save** → klik **START MCP STANDBY ('JARVIS')**.
     3. Di chat Antigravity, ketik:
        > *"Aktifkan Jarvis Voice Mode pakai MCP jarvis (`jarvis_wait_inbox`, `jarvis_reply`, `jarvis_see`, `jarvis_find`, `jarvis_act`, `jarvis_android`)."*

### Keamanan Windows
- **HumanOverrideGuard:** gerak mouse `>48px` atau tekan **`ESC`** = AI langsung stop instan.
- **Safe Mode (default ON):** perintah shell berbahaya (`rm -rf`, `shutdown`, `format`, `reg delete`) butuh dialog konfirmasi.
- **Emergency Stop:** tombol merah **EMERGENCY STOP (ESC)** di HUD atau `Ctrl+Shift+Esc`.

---

## 4. Install di HP Android (`android/`)

1. Salin APK **`jarvis-android-debug.apk`** (atau `android/app/build/outputs/apk/debug/app-debug.apk`) ke HP Android dan install.
2. Ketuk **Enable Phone Control** → aktifkan **J.A.R.V.I.S. Device Control** di menu *Accessibility*.
   - *(Khusus Android 13+ / Xiaomi HyperOS: jika Accessibility ter-lock, buka **Settings → Apps → J.A.R.V.I.S. → ikon ⋮ kanan atas → Allow restricted settings**. Pastikan juga izin **Display pop-up windows while running in background** & **Get installed apps** aktif agar `open_app` dan Siri Floating Overlay berjalan mulus.)*
3. Buka **Settings (⚙)** di dalam aplikasi:
   - **Mode Gemini Live (Free Tier):** tempel Gemini API Key (`aistudio.google.com/api-keys`) → **Simpan**.
   - **Mode Antigravity MCP (0 API Key):** pilih tombol **Antigravity MCP (0 API Key)**, isi **Windows PC LAN IP** + **Port (`8765`)** + **6-Digit PIN** dari header J.A.R.V.I.S. Windows → **Simpan**. *(Opsional: ketuk **Download Pack Offline ID+EN (340 MB)** di Settings jika ingin transkrip suara 100% offline di HP.)*
4. Ketuk **Arc Reactor** di tengah layar → J.A.R.V.I.S. masuk **Offline Standby (0 beep, 0 kuota)**:
   - Bilang **"Jarvis, buka YouTube"** → Floating Overlay ala Siri langsung muncul & langsung dieksekusi!
   - Bilang **"Jarvis"** saja → langsung muncul & menyapa *"Ya, ada apa?"*
   - Diam 10 detik atau bilang **"Bye Jarvis"** → otomatis hilang & balik Standby.

---

## 5. Hubungkan Windows ↔ Android (LAN Bridge)

1. Pastikan Laptop Windows dan HP Android di **Wi-Fi yang sama** (atau pakai **Tailscale** untuk akses jarak jauh).
2. Lihat bar atas di J.A.R.V.I.S. Windows:
   ```text
   Android Bridge: ws://192.168.x.x:8765  |  PIN: 123456
   ```
3. Masukkan IP, Port, dan PIN tersebut di **Settings** J.A.R.V.I.S. Android → **Simpan**.
4. Jika Windows Firewall menanyakan izin jaringan lokal untuk Python, pilih **Allow (Private network)**.
5. Setelah **PC Linked / Android Linked**, kamu bisa kontrol laptop dari HP, kontrol HP dari laptop, dan menjalankan HP dengan **kuota Antigravity (0 API Key)**!
