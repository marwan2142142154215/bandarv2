"""
SNIPER WEB APP - Gabungan KENTOT + CekBonus
Backend Flask: REST API untuk cek transaksi, scatter, bonus, dan antrian batch
Berjalan di Railway tanpa buka tab browser
"""

import json
import os
import re
import time
import threading
import requests
import logging
from datetime import datetime, date
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

app = Flask(__name__, static_folder="../frontend", static_url_path="")
CORS(app)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sniper")

# ──────────────────────────────────────────────────────────────────────
# IN-MEMORY STATE  (ganti dengan DB/Redis untuk production multi-instance)
# ──────────────────────────────────────────────────────────────────────
state = {
    "jutawanResults": [],      # hasil cek
    "txQueue": [],             # antrian
    "processingKeys": set(),   # keys sedang diproses
    "config": {
        "adminUrl": os.getenv("DEFAULT_ADMIN_URL", "https://agent.png777.com"),
        "executorName": os.getenv("EXECUTOR_NAME", "sniper"),
        "startDate": str(date.today()),
        "endDate": str(date.today()),
        "todayDate": str(date.today()),
        "agentHeaders": {},
        "processMode": "api_full",
        "appsScriptUrl": os.getenv(
            "APPS_SCRIPT_URL",
            "https://script.google.com/macros/s/AKfycbyhynzpNM7BbAtKmAmO5oQKITrdL36IrKv6qXlVBtD9ZP6GT3_evbvVXhcJygJYN16cqA/exec"
        ),
        "maxConcurrent": int(os.getenv("MAX_CONCURRENT", "5")),
    },
    "activeCount": 0,
    "lock": threading.Lock(),
}

BONUSSMB_URL = "https://bonussmb.com/tickets"
PUBLIC_API   = "https://public-api.u2uyu876x.com/web-api/operator-proxy/v1/History/GetBetHistory"

# ──────────────────────────────────────────────────────────────────────
# UTILS
# ──────────────────────────────────────────────────────────────────────

def today_str():
    return str(date.today())

def parse_number(s):
    if s is None:
        return None
    s = str(s).replace(",", "").strip()
    try:
        v = float(s)
        return v if v == v else None  # NaN check
    except Exception:
        return None

def is_error_title(title):
    t = str(title or "").lower()
    return "gagal" in t or t.startswith("error") or "tidak ditemukan" in t or "none" == t

def derive_status_cek(result):
    title = str(result.get("scatterTitle", "")).lower()
    if "error" in title or "gagal" in title or "tidak ditemukan" in title:
        return "Cek gagal"
    debet = parse_number(result.get("debetValue"))
    scatter = result.get("scatterCount")
    if debet is None or scatter is None:
        return "Cek gagal"
    if debet <= 0 or (isinstance(scatter, (int, float)) and scatter <= 0):
        return "Cek gagal"
    return "Sukses cek"

def build_auth_headers(agent_headers: dict) -> dict:
    h = {
        "accept": "application/json, text/javascript, */*; q=0.01",
        "x-requested-with": "XMLHttpRequest",
    }
    for k, v in (agent_headers or {}).items():
        if k and v is not None:
            h[k] = str(v).replace("\r\n", " ").replace("\n", " ").strip()
    return h

def has_usable_token(agent_headers: dict) -> bool:
    return bool(str((agent_headers or {}).get("X-Access-Token", "")).strip())

def format_date_for_query(d: str) -> str:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(d or "").strip())
    if m:
        return f"{m.group(1)}-{int(m.group(2))}-{int(m.group(3))}"
    return d

def tx_key(user_id, tx_id):
    return f"{str(user_id).strip()}|{str(tx_id).strip()}"

# ──────────────────────────────────────────────────────────────────────
# CORE API CALLS  (menggantikan chrome.scripting.executeScript)
# ──────────────────────────────────────────────────────────────────────

def query_transaction_history(base_url, user_id, tx_id, start_date, end_date, agent_headers, max_pages=2):
    """
    Sama dengan queryTransactionHistoryListForUser di background.min.js
    tapi dijalankan server-side via requests
    """
    base = str(base_url or "").rstrip("/")
    headers = build_auth_headers(agent_headers)
    tx_id_str = str(tx_id or "")

    for page in range(1, max_pages + 1):
        params = {
            "userId": str(user_id or ""),
            "pageNo": str(page),
            "pageSize": "300",
            "startDate": format_date_for_query(start_date),
            "endDate": format_date_for_query(end_date),
            "gameCategory": "",
            "gameType": "",
            "gameId": "",
            "transactionId": tx_id_str,
        }
        url = f"{base}/game-oc/ida/transaction/history/queryTransactionHistoryListForUser"
        try:
            r = requests.get(url, params=params, headers=headers, timeout=15)
            data = r.json()
        except Exception as e:
            log.warning(f"query_transaction_history page={page} error: {e}")
            return None, str(e)

        if not data.get("success"):
            msg = data.get("message", "API response invalid")
            return None, msg

        records = data.get("result", {}).get("records", [])
        if not records:
            return None, "not_found"

        # filter by tx_id
        matched = [
            rec for rec in records
            if tx_id_str in str(rec.get("keteranganId", "")) or
               tx_id_str in str(rec.get("keterangan", ""))
        ]
        if matched:
            # prefer status Pertaruhan/betting
            for rec in matched:
                s = str(rec.get("status_dictText", "")).lower()
                if rec.get("status") == "03" or "betting" in s or "pertaruhan" in s:
                    return rec, None
            return matched[0], None

        pages_total = data.get("result", {}).get("pages", 0)
        if page >= pages_total:
            break

    return None, "not_found"


def get_bet_history(tx19, token, agent_headers):
    """
    Sama dengan getBetHistory di background.min.js
    Coba beberapa variasi request
    """
    headers = build_auth_headers(agent_headers)
    url = PUBLIC_API
    attempts = [
        {"method": "GET",  "params": {"psid": tx19, "sid": tx19, "lang": "en", "t": token}},
        {"method": "GET",  "params": {"psid": tx19, "sid": tx19, "lang": "en"}},
        {"method": "POST", "json": {"psid": tx19, "sid": tx19, "lang": "en", "t": token}},
    ]
    last_err = None
    for attempt in attempts:
        try:
            m = attempt["method"]
            if m == "GET":
                r = requests.get(url, params=attempt.get("params"), headers=headers, timeout=15)
            else:
                r = requests.post(url, json=attempt.get("json"), headers=headers, timeout=15)
            r.raise_for_status()
            return r.json(), None
        except Exception as e:
            last_err = str(e)
    return None, last_err


def detect_scatter_from_json(data):
    """Port dari detectScatterFromJson"""
    found = False
    title = ""
    max_val = None
    seen = set()

    def walk(obj):
        nonlocal found, max_val
        if id(obj) in seen:
            return
        seen.add(id(obj))
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if "scatter" in kl:
                    found = True
                    n = parse_number(v)
                    if n is not None:
                        if max_val is None or n > max_val:
                            max_val = n
                if isinstance(v, str) and ("scatter" in v.lower() or "payout_scatter" in v.lower()):
                    found = True
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    if found:
        if max_val is not None:
            title = str(int(max_val)) if max_val == int(max_val) else str(max_val)
            return {"found": True, "title": f"Scatter: {title}", "count": int(max_val) if max_val else None}
        return {"found": True, "title": "Scatter: FOUND", "count": None}
    return {"found": False, "title": "", "count": None}


def find_betting_from_json(data):
    """Port dari findFirstByKeyHints untuk stake/betting"""
    hints = ["stake", "betting", "bet", "wager", "totalbet", "total_bet"]
    seen = set()

    def walk(obj):
        if id(obj) in seen:
            return None
        seen.add(id(obj))
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if any(h in kl for h in hints):
                    n = parse_number(v)
                    if n is not None:
                        return n
                    if isinstance(v, str) and v.strip():
                        return v.strip()
            for v in obj.values():
                r = walk(v)
                if r is not None:
                    return r
        elif isinstance(obj, list):
            for item in obj:
                r = walk(item)
                if r is not None:
                    return r
        return None

    return walk(data)


def post_to_apps_script(data, apps_script_url):
    """Kirim data ke Google Apps Script"""
    try:
        requests.post(
            apps_script_url,
            json=data,
            timeout=10,
            headers={"Content-Type": "application/json"},
        )
        log.info(f"✅ Sent to Apps Script: {data.get('userId')} | {data.get('transactionId')}")
    except Exception as e:
        log.warning(f"Apps Script post failed: {e}")


# ──────────────────────────────────────────────────────────────────────
# PROSES ITEM VIA API (tanpa buka tab browser!)
# ──────────────────────────────────────────────────────────────────────

def process_item_via_api(item: dict):
    """
    Core logic dari processItemViaApi di background.min.js
    Dijalankan server-side, tanpa Chrome, tanpa tab
    """
    cfg = state["config"]
    agent_headers = cfg.get("agentHeaders", {})
    admin_url = cfg.get("adminUrl", "https://agent.png777.com")
    start_date = cfg.get("startDate", today_str())
    end_date = cfg.get("endDate", today_str())
    executor = cfg.get("executorName", "sniper")
    apps_script_url = cfg.get("appsScriptUrl", "")
    mode = cfg.get("processMode", "api_full")

    user_id = str(item.get("userId", "")).strip().split()[0]
    user_id_raw = str(item.get("userIdRaw", user_id))
    tx_id = str(item.get("transactionId", "")).strip()
    betting_exp = item.get("betting")

    result_base = {
        "userId": user_id,
        "userIdRaw": user_id_raw,
        "transactionId": tx_id,
        "expectedBetting": str(betting_exp).strip() if betting_exp is not None else "",
        "detailBetting": "",
        "debetValue": "N/A",
        "scatterTitle": "",
        "scatterCount": None,
        "statusCek": "Cek gagal",
        "bonussmbStatus": "",
        "bonussmbDetail": "",
        "executorName": executor,
    }

    # Step 1: Ambil transaksi dari admin
    rec, err = query_transaction_history(admin_url, user_id, tx_id, start_date, end_date, agent_headers)
    if not rec:
        result_base["scatterTitle"] = f"Error: Transaksi tidak ditemukan (API) - {err}"
        save_result(result_base, apps_script_url)
        return

    debet_val = str(rec.get("debet", "0"))
    status_text = str(rec.get("status_dictText", rec.get("status", ""))).strip()
    game_name = str(rec.get("gameName", "")).strip()
    tx19 = tx_id[:19]
    token = str(agent_headers.get("X-Access-Token", ""))

    result_base["debetValue"] = debet_val
    scatter_title = f"OK: {status_text}" if status_text else "OK"
    detail_betting = ""

    # Step 2: Ambil bet history untuk scatter (mode api_full)
    if mode == "api_full":
        bet_data, err2 = get_bet_history(tx19, token, agent_headers)
        if bet_data:
            scatter_info = detect_scatter_from_json(bet_data)
            betting_val = find_betting_from_json(bet_data)
            if betting_val is not None:
                detail_betting = str(betting_val)
            if scatter_info["found"]:
                scatter_title = scatter_info["title"]
                result_base["scatterCount"] = scatter_info["count"]
            else:
                scatter_title = "Scatter: NONE"
        else:
            scatter_title = f"Error: DetailHistory {err2}"

    result_base["scatterTitle"] = scatter_title
    result_base["detailBetting"] = detail_betting
    result_base["statusCek"] = derive_status_cek(result_base)
    if result_base["statusCek"] == "Sukses cek":
        result_base["bonussmbStatus"] = "Pending input"

    save_result(result_base, apps_script_url)


def save_result(result: dict, apps_script_url=""):
    """Simpan hasil ke state dan kirim ke Apps Script"""
    with state["lock"]:
        key = tx_key(result.get("userId", ""), result.get("transactionId", ""))
        existing = next(
            (r for r in state["jutawanResults"] if tx_key(r.get("userId",""), r.get("transactionId","")) == key),
            None
        )
        if existing:
            existing.update(result)
        else:
            state["jutawanResults"].append(dict(result))

        # hapus dari processingKeys
        state["processingKeys"].discard(key)
        if state["activeCount"] > 0:
            state["activeCount"] -= 1

    if apps_script_url:
        threading.Thread(target=post_to_apps_script, args=(result, apps_script_url), daemon=True).start()

    # lanjutkan antrian
    threading.Thread(target=process_next_batch, daemon=True).start()


def process_next_batch():
    """Worker: ambil dari antrian dan proses concurrently"""
    cfg = state["config"]
    max_c = cfg.get("maxConcurrent", 5)
    agent_headers = cfg.get("agentHeaders", {})

    with state["lock"]:
        if state["activeCount"] >= max_c:
            return
        if not state["txQueue"]:
            return
        if not has_usable_token(agent_headers) and cfg.get("processMode") == "api_full":
            log.warning("⏸ Tidak ada X-Access-Token. Set header dulu.")
            return

        # filter yang sudah sukses
        done_keys = {
            tx_key(r.get("userId",""), r.get("transactionId",""))
            for r in state["jutawanResults"]
            if not is_error_title(r.get("scatterTitle",""))
        }
        available = max_c - state["activeCount"]
        batch = []
        remaining = []
        for item in state["txQueue"]:
            k = tx_key(item.get("userId",""), item.get("transactionId",""))
            if k in done_keys or k in state["processingKeys"]:
                continue
            if len(batch) < available:
                batch.append(item)
                state["processingKeys"].add(k)
                state["activeCount"] += 1
            else:
                remaining.append(item)

        state["txQueue"] = [i for i in state["txQueue"] if tx_key(i.get("userId",""), i.get("transactionId","")) not in {tx_key(b.get("userId",""), b.get("transactionId","")) for b in batch}]

    for item in batch:
        threading.Thread(target=process_item_via_api, args=(item,), daemon=True).start()


# ──────────────────────────────────────────────────────────────────────
# REST API ENDPOINTS
# ──────────────────────────────────────────────────────────────────────

@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "time": today_str()})


@app.route("/api/config", methods=["GET"])
def get_config():
    cfg = dict(state["config"])
    cfg.pop("agentHeaders", None)  # jangan expose token
    return jsonify(cfg)


@app.route("/api/config", methods=["POST"])
def set_config():
    data = request.json or {}
    with state["lock"]:
        for k in ["adminUrl", "executorName", "startDate", "endDate", "processMode", "maxConcurrent", "appsScriptUrl"]:
            if k in data:
                state["config"][k] = data[k]
        if "agentHeaders" in data:
            state["config"]["agentHeaders"] = data["agentHeaders"]
        state["config"]["todayDate"] = today_str()
    return jsonify({"status": "ok"})


@app.route("/api/parse-headers", methods=["POST"])
def parse_headers():
    """
    Parse blok teks header seperti di popup CekBonus
    Input: { "raw": "X-Access-Token: abc\nX-Agent-User: name" }
    """
    raw = (request.json or {}).get("raw", "")
    alias_map = {
        "x-access-token": "X-Access-Token",
        "x-agent-pkid": "X-Agent-Pkid",
        "x-agent-role": "X-Agent-Role",
        "x-agent-suid": "X-Agent-Suid",
        "x-agent-user": "X-Agent-User",
        "x-agent-userid": "X-Agent-UserId",
    }
    result = {}
    lines = [l.strip() for l in str(raw).splitlines() if l.strip()]
    for i, line in enumerate(lines):
        if ":" in line:
            idx = line.index(":")
            key = alias_map.get(line[:idx].strip().lower())
            val = line[idx+1:].strip()
            if key and val:
                result[key] = val
        else:
            key = alias_map.get(line.lower())
            if key and i+1 < len(lines) and lines[i+1].lower() not in alias_map:
                result[key] = lines[i+1]

    return jsonify({"headers": result, "valid": bool(result.get("X-Access-Token"))})


@app.route("/api/queue", methods=["GET"])
def get_queue():
    with state["lock"]:
        return jsonify({
            "txQueue": state["txQueue"],
            "activeCount": state["activeCount"],
            "queueLength": len(state["txQueue"]),
        })


@app.route("/api/queue", methods=["POST"])
def add_to_queue():
    """
    Tambah tiket ke antrian
    Body: { "items": [{ "userId":"...", "transactionId":"...", "betting":"..." }] }
    atau single: { "userId":"...", "transactionId":"...", "betting":"..." }
    """
    data = request.json or {}
    items = data.get("items", [])
    if not items:
        # single item
        if data.get("userId") and data.get("transactionId"):
            items = [data]

    added = 0
    skipped = 0
    with state["lock"]:
        done_keys = {
            tx_key(r.get("userId",""), r.get("transactionId",""))
            for r in state["jutawanResults"]
            if not is_error_title(r.get("scatterTitle",""))
        }
        q_keys = {tx_key(i.get("userId",""), i.get("transactionId","")) for i in state["txQueue"]}
        for item in items:
            uid = str(item.get("userId","")).strip()
            txid = str(item.get("transactionId","")).strip().split("-")[0].strip()
            if not uid or not txid:
                continue
            k = tx_key(uid, txid)
            if k in done_keys or k in q_keys or k in state["processingKeys"]:
                skipped += 1
                continue
            state["txQueue"].append({
                "userId": uid,
                "userIdRaw": str(item.get("userIdRaw", uid)),
                "transactionId": txid,
                "betting": item.get("betting"),
                "expectedScatter": item.get("expectedScatter"),
            })
            q_keys.add(k)
            added += 1

    if added > 0:
        threading.Thread(target=process_next_batch, daemon=True).start()

    return jsonify({"status": "ok", "added": added, "skipped": skipped, "total": added + skipped})


@app.route("/api/queue", methods=["DELETE"])
def clear_queue():
    with state["lock"]:
        state["txQueue"] = []
    return jsonify({"status": "ok"})


@app.route("/api/results", methods=["GET"])
def get_results():
    with state["lock"]:
        return jsonify({
            "results": state["jutawanResults"],
            "total": len(state["jutawanResults"]),
            "activeCount": state["activeCount"],
        })


@app.route("/api/results", methods=["DELETE"])
def clear_results():
    with state["lock"]:
        state["jutawanResults"] = []
        state["txQueue"] = []
        state["processingKeys"] = set()
        state["activeCount"] = 0
    return jsonify({"status": "ok"})


@app.route("/api/check-single", methods=["POST"])
def check_single():
    """Cek satu tiket langsung (masuk antrian prioritas)"""
    data = request.json or {}
    uid = str(data.get("userId","")).strip()
    txid = str(data.get("transactionId","")).strip().split("-")[0].strip()
    if not uid or not txid:
        return jsonify({"status": "error", "reason": "param"}), 400

    with state["lock"]:
        k = tx_key(uid, txid)
        if k in state["processingKeys"]:
            return jsonify({"status": "skipped", "reason": "already_processing"})
        # insert di depan antrian
        state["txQueue"].insert(0, {
            "userId": uid,
            "userIdRaw": uid,
            "transactionId": txid,
            "betting": data.get("betting"),
            "expectedScatter": data.get("expectedScatter"),
        })

    threading.Thread(target=process_next_batch, daemon=True).start()
    return jsonify({"status": "started"})


@app.route("/api/retry/<user_id>/<tx_id>", methods=["POST"])
def retry_item(user_id, tx_id):
    """Ulangi cek untuk item yang gagal"""
    with state["lock"]:
        # hapus dari results supaya bisa diproses ulang
        state["jutawanResults"] = [
            r for r in state["jutawanResults"]
            if not (str(r.get("userId","")) == user_id and str(r.get("transactionId","")) == tx_id)
        ]
        k = tx_key(user_id, tx_id)
        state["processingKeys"].discard(k)
        state["txQueue"].insert(0, {"userId": user_id, "transactionId": tx_id})

    threading.Thread(target=process_next_batch, daemon=True).start()
    return jsonify({"status": "ok"})


@app.route("/api/batch/start", methods=["POST"])
def start_batch():
    """Mulai proses semua antrian"""
    threading.Thread(target=process_next_batch, daemon=True).start()
    return jsonify({"status": "started", "queue": len(state["txQueue"])})


@app.route("/api/bulk-parse", methods=["POST"])
def bulk_parse():
    """
    Parse teks bulk seperti textarea di CekBonus index.html
    Format: userId,txId,betting (satu baris per tiket)
    """
    data = request.json or {}
    raw = str(data.get("raw", ""))
    items = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            items.append({
                "userId": parts[0],
                "transactionId": parts[1],
                "betting": parts[2] if len(parts) > 2 else None,
            })
    return jsonify({"items": items, "count": len(items)})


@app.route("/api/status", methods=["GET"])
def get_status():
    with state["lock"]:
        total = len(state["jutawanResults"])
        sukses = sum(1 for r in state["jutawanResults"] if r.get("statusCek") == "Sukses cek")
        gagal = sum(1 for r in state["jutawanResults"] if r.get("statusCek") == "Cek gagal")
        pending = total - sukses - gagal
        return jsonify({
            "activeCount": state["activeCount"],
            "queueLength": len(state["txQueue"]),
            "totalResults": total,
            "sukses": sukses,
            "gagal": gagal,
            "pending": pending,
        })


# ──────────────────────────────────────────────────────────────────────
# SPA FALLBACK (serve frontend)
# ──────────────────────────────────────────────────────────────────────

@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_spa(path):
    static_dir = os.path.join(os.path.dirname(__file__), "../frontend")
    file_path = os.path.join(static_dir, path)
    if path and os.path.exists(file_path) and os.path.isfile(file_path):
        return send_from_directory(static_dir, path)
    return send_from_directory(static_dir, "index.html")


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    log.info(f"🚀 SNIPER Web App running on port {port}")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
