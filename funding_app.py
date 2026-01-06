from flask import Flask, jsonify, render_template_string
import requests
import time
import threading

def format_countdown(seconds):
    if seconds < 0:
        return "passed"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}h {m}m"
    return f"{m}m {s}s"

app = Flask(__name__)

# ================= SETTINGS =================
ALERT_COOLDOWN_SECONDS = 300  # 5 minutes

MAX_TIME_DIFF_MINUTES = 60
ALERT_BEFORE_MINUTES = 5
MIN_SPREAD_ALERT = 0.13

ALERT_CHECK_INTERVAL = 30  # seconds

DISCORD_EARLY_WEBHOOK = "https://discord.com/api/webhooks/1455798543913848954/gtafFzi-LF-wwbBTtEqmd0xAppLpXBPric3YuLhBHvDlykoa2KkCUWcPCyjg0W9fWCok"
DISCORD_SAME_WEBHOOK  = "https://discord.com/api/webhooks/1455439191583232115/lVhFE0gf1QXfyiYoBhmBRvtCb-euIqB1flqUzA9TCXFkHSmQ--XLi41ULYk3R0tpISvR"

sent_alerts = {}
sent_messages = {}   # 🔥 ADDED (for auto delete)

def clean_sent_alerts(expire_after_minutes=10):
    now = int(time.time())
    expire_seconds = expire_after_minutes * 60

    to_delete = []
    for key, ts in sent_alerts.items():
        if now > ts + expire_seconds:
            to_delete.append(key)

    for k in to_delete:
        del sent_alerts[k]

HTML = """
<!DOCTYPE html>
<html>
<head>
<title>Funding Arbitrage</title>
<meta name="viewport" content="width=device-width, initial-scale=1">

<style>
body {
    background-color: #000;
    color: #eaeaea;
    font-family: Arial, sans-serif;
    padding: 12px;
}

h2 {
    color: #ffffff;
}

table {
    width: 100%;
    border-collapse: collapse;
    font-size: 14px;
}

th {
    background: #111;
    color: #fff;
    padding: 8px;
    border: 1px solid #333;
}

td {
    padding: 8px;
    border: 1px solid #222;
    text-align: center;
}

.good { background:#000000; }
.warn { background:#000000; }


.spreadHigh { color: #00ff88; font-weight: bold; }
.spreadMid  { color: #ffb300; font-weight: bold; }
.spreadLow  { color: #ff5252; font-weight: bold; }

</style>
</head>

<body>

<h2>Funding Arbitrage</h2>

<table>
<thead>
<tr>
    <th>Symbol</th>
    <th>Binance %</th>
    <th>Bybit %</th>
    <th>Spread %</th>
    <th>Binance Funding</th>
    <th>Bybit Funding</th>
    <th>Status</th>
    <th>Action</th>
</tr>
</thead>

<tbody id="table"></tbody>
</table>

<script>
function countdown(ts){
    let d = ts - Math.floor(Date.now()/1000);
    if (d < 0) d = 0;
    let h = Math.floor(d/3600);
    let m = Math.floor((d%3600)/60);
    let s = d % 60;
    return h+"h "+m+"m "+s+"s";
}

async function load(){
    let res = await fetch("/data");
    let data = await res.json();
    let html = "";

    data.forEach(x => {
        let spreadClass =
            x.spread >= 0.30 ? "spreadHigh" :
            x.spread >= 0.13 ? "spreadMid" : "spreadLow";

        html += `
        <tr class="${x.color}">
            <td>${x.symbol}</td>
            <td>${x.binance}</td>
            <td>${x.bybit}</td>
            <td class="${spreadClass}">${x.spread}</td>
            <td>${countdown(x.b_next)}</td>
            <td>${countdown(x.y_next)}</td>
            <td>${x.status}</td>
            <td>${x.action}</td>
        </tr>`;
    });

    document.getElementById("table").innerHTML = html;
}

load();
setInterval(load, 1000);
</script>

</body>
</html>
"""


# ================= BINANCE =================
def get_binance():
    url = "https://fapi.binance.com/fapi/v1/premiumIndex"
    r = requests.get(url, timeout=5).json()
    data = {}
    for x in r:
        data[x["symbol"]] = {
            "rate": float(x["lastFundingRate"]) * 100,
            "next": int(x["nextFundingTime"]) // 1000
        }
    return data

# ================= BYBIT =================
def get_bybit():
    url = "https://api.bybit.com/v5/market/tickers"
    r = requests.get(url, params={"category": "linear"}, timeout=5).json()
    data = {}
    for x in r["result"]["list"]:
        if x["symbol"].endswith("USDT") and x.get("nextFundingTime"):
            data[x["symbol"]] = {
                "rate": float(x["fundingRate"]) * 100,
                "next": int(x["nextFundingTime"]) // 1000
            }
    return data

# ================= DISCORD ALERT =================
def send_discord_alert(r):
    now = int(time.time())

    b_left = format_countdown(r["b_next"] - now)
    y_left = format_countdown(r["y_next"] - now)

    if r["binance_earlier"] or r["bybit_earlier"]:
        webhook = DISCORD_EARLY_WEBHOOK
    else:
        webhook = DISCORD_SAME_WEBHOOK

    if r["binance_earlier"]:
        early_line = f"⏰ **Binance funds earlier** ({b_left})"
    elif r["bybit_earlier"]:
        early_line = f"⏰ **Bybit funds earlier** ({y_left})"
    else:
        early_line = "⏰ **Both fund at same time**"

    if r["binance_earlier"]:
        funding_line = f"Binance (EARLY): **{r['binance']}%** ⏰ `{b_left}`"
    elif r["bybit_earlier"]:
        funding_line = f"Bybit (EARLY): **{r['bybit']}%** ⏰ `{y_left}`"
    else:
        funding_line = (
            f"Binance: **{r['binance']}%** ⏰ `{b_left}`\n"
            f"Bybit: **{r['bybit']}%** ⏰ `{y_left}`"
        )

    msg = {
        "content": (
            f"🚨 **Funding Arbitrage Alert** 🚨\n\n"
            f"**{r['symbol']}**\n\n"
            f"{funding_line}\n"
            f"Spread: **{r['spread']}%**\n\n"
            f"{early_line}\n\n"
            f"**Action:** `{r['action']}`"
        )
    }

    try:
        # 🔥 wait=true allows us to get message ID
        res = requests.post(webhook + "?wait=true", json=msg, timeout=5)

        if res.status_code == 200:
            msg_id = res.json()["id"]
            funding_time = min(r["b_next"], r["y_next"])
            key = f"{r['symbol']}_{funding_time}"

            sent_messages[key] = {
                "webhook": webhook,
                "msg_id": msg_id,
                "delete_at": funding_time
            }

    except Exception as e:
        print("Discord error:", e)

# ================= DATA BUILDER =================
def build_rows():
    rows = []
    alert_rows = []

    bnc = get_binance()
    byb = get_bybit()
    now = int(time.time())

    for sym in bnc:
        if sym not in byb:
            continue

        b, y = bnc[sym], byb[sym]
        spread = round(abs(b["rate"] - y["rate"]), 4)

        funding_time = min(b["next"], y["next"])
        minutes_left = (funding_time - now) / 60

        status = "VALID" if minutes_left >= 0 else "EXPIRED"
        color = "good" if status == "VALID" else "warn"

        action = (
            "SHORT Binance / LONG Bybit"
            if b["rate"] > y["rate"]
            else "LONG Binance / SHORT Bybit"
        )

        row = {
            "symbol": sym,
            "binance": round(b["rate"], 4),
            "bybit": round(y["rate"], 4),
            "spread": spread,
            "b_next": b["next"],
            "y_next": y["next"],
            "status": status,
            "color": color,
            "action": action,
            "binance_earlier": b["next"] < y["next"],
            "bybit_earlier": y["next"] < b["next"]
        }

        rows.append(row)

        if spread >= MIN_SPREAD_ALERT and 0 < minutes_left <= ALERT_BEFORE_MINUTES:
            alert_rows.append(row)

    rows.sort(key=lambda x: x["spread"], reverse=True)
    alert_rows.sort(key=lambda x: x["spread"], reverse=True)

    best_per_funding = {}
    for r in alert_rows:
        ftime = min(r["b_next"], r["y_next"])
        if ftime not in best_per_funding or r["spread"] > best_per_funding[ftime]["spread"]:
            best_per_funding[ftime] = r

    alert_rows = list(best_per_funding.values())

    clean_sent_alerts()

    for r in alert_rows:
        key = f"{r['symbol']}_{min(r['b_next'], r['y_next'])}"

        if key in sent_alerts:
            continue

        send_discord_alert(r)
        sent_alerts[key] = int(time.time())

    return rows

# ================= AUTO DELETE WORKER =================
def auto_delete_worker():
    while True:
        now = int(time.time())
        to_remove = []

        for key, info in sent_messages.items():
            if now >= info["delete_at"]:
                try:
                    url = f"{info['webhook']}/messages/{info['msg_id']}"
                    requests.delete(url, timeout=5)
                except:
                    pass
                to_remove.append(key)

        for k in to_remove:
            del sent_messages[k]

        time.sleep(10)

# ================= API =================
@app.route("/data")
def data():
    return jsonify(build_rows())

# ================= UI =================
@app.route("/")
def index():
    return render_template_string(HTML)


# ================= RUN =================
def background_alert_loop():
    while True:
        try:
            build_rows()
        except:
            pass
        time.sleep(30)

if __name__ == "__main__":
    threading.Thread(target=background_alert_loop, daemon=True).start()
    threading.Thread(target=auto_delete_worker, daemon=True).start()
    import os

port = int(os.environ.get("PORT", 5000))
app.run(host="0.0.0.0", port=port, debug=False)
