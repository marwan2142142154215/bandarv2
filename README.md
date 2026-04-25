# SNIPER — Scatter & Bonus Checker Web App

Gabungan **KENTOT v1.0.2** + **CekBonus V5.9.1** dalam satu web app yang bisa di-deploy ke Railway.  
Berjalan **tanpa buka tab browser** — semua eksekusi dilakukan server-side via API langsung.

---

## 🏗 Struktur

```
sniper-app/
├── backend/
│   ├── __init__.py
│   └── app.py          ← Flask REST API (core logic)
├── frontend/
│   └── index.html      ← SPA single-file (HTML + CSS + JS)
├── requirements.txt
├── Procfile
├── railway.json
└── .env.example
```

---

## 🚀 Deploy ke Railway

### 1. Push ke GitHub

```bash
cd sniper-app
git init
git add .
git commit -m "SNIPER web app"
git remote add origin https://github.com/kamu/sniper-app.git
git push -u origin main
```

### 2. Buat project di Railway

1. Buka https://railway.app
2. **New Project → Deploy from GitHub repo**
3. Pilih repo `sniper-app`

### 3. Set Environment Variables di Railway

| Key | Value |
|-----|-------|
| `DEFAULT_ADMIN_URL` | `https://agent.png777.com` (atau URL admin kamu) |
| `EXECUTOR_NAME` | Nama kamu |
| `MAX_CONCURRENT` | `5` (maks proses paralel) |
| `APPS_SCRIPT_URL` | URL Google Apps Script (opsional) |

Railway akan set `PORT` otomatis — **jangan di-set manual**.

### 4. Generate Domain

Di Railway → Settings → Domains → **Generate Domain**

---

## 💡 Cara Pakai

### Step 1 — Buka URL Railway

Buka URL yang di-generate Railway (misal: `https://sniper-xxxx.railway.app`)

### Step 2 — Set Headers API

Di sidebar kiri, paste headers dari admin panel:
```
X-Access-Token: abc123...
X-Agent-User: namakamu
X-Agent-Pkid: 123
X-Agent-Role: agent
X-Agent-Suid: xyz
X-Agent-UserId: 456
```

Klik **"Simpan Headers"** → badge berubah jadi ✓ Valid

### Step 3 — Set Config

- **URL Admin**: URL admin panel (contoh: `https://agent.png777.com`)
- **Nama Eksekutor**: nama kamu
- **Tanggal**: range tanggal transaksi yang mau dicek

Klik **"Simpan Config"**

### Step 4 — Input Tiket

**Cara 1 — Satu per satu** (Tab "Input Tiket"):
- Isi User ID + Tx ID + Betting
- Klik **"⚡ Cek Sekarang"** → langsung proses
- atau klik **"+ Tambah ke Antrian"** → batch nanti

**Cara 2 — Bulk** (Tab "Bulk / CSV"):
```
123456,20250401123456789,200
789012,20250401987654321,500
```
Klik **"Parse & Tambah ke Antrian"**, lalu **"▶ Mulai Batch"**

### Step 5 — Pantau Hasil

Tab **"Hasil"** → tabel update otomatis setiap 2 detik  
Status: ✅ OK / ❌ GAGAL / ⏳ PENDING

---

## 🔌 REST API (untuk integrasi)

```
GET  /api/health           → cek server
GET  /api/status           → statistik real-time
GET  /api/config           → baca config
POST /api/config           → simpan config + headers
POST /api/parse-headers    → parse blok teks header
POST /api/queue            → tambah ke antrian
GET  /api/queue            → lihat antrian
DELETE /api/queue          → kosongkan antrian
POST /api/check-single     → cek satu tiket (prioritas)
GET  /api/results          → semua hasil
DELETE /api/results        → hapus semua
POST /api/retry/{uid}/{txid} → ulangi yang gagal
POST /api/batch/start      → mulai proses batch
POST /api/bulk-parse       → parse teks CSV → items
```

### Contoh: Kirim antrian via curl

```bash
curl -X POST https://sniper-xxxx.railway.app/api/queue \
  -H "Content-Type: application/json" \
  -d '{"items":[{"userId":"123","transactionId":"20250401123456789","betting":"200"}]}'
```

### Contoh: Simpan headers

```bash
curl -X POST https://sniper-xxxx.railway.app/api/config \
  -H "Content-Type: application/json" \
  -d '{
    "adminUrl": "https://agent.png777.com",
    "agentHeaders": {
      "X-Access-Token": "abc123",
      "X-Agent-User": "nama"
    }
  }'
```

---

## ⚙️ Logika Utama (dari kedua ekstensi)

| Fitur | Sumber | Implementasi |
|-------|--------|--------------|
| Query transaksi admin | `background.min.js` (CekBonus) | `query_transaction_history()` |
| Ambil bet history & scatter | `background.min.js` (CekBonus) | `get_bet_history()` + `detect_scatter_from_json()` |
| Verifikasi nominal betting | `background.js` (KENTOT) | `find_betting_from_json()` |
| Antrian + concurrency | kedua | `process_next_batch()` threading |
| Apps Script logging | kedua | `post_to_apps_script()` |
| Parse header block | `popup.min.js` (CekBonus) | `/api/parse-headers` |
| Bulk parse tiket | `index.js` (KENTOT) | `/api/bulk-parse` |

---

## 🔒 Keamanan

- Semua headers API disimpan **in-memory** di server (tidak ke disk, tidak ke client)
- Untuk production: tambahkan auth middleware (Bearer token / basic auth)
- Gunakan HTTPS (Railway otomatis handle ini)
