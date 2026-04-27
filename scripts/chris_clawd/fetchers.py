"""
chris_clawd — data fetchers for daily reports
"""

import json
import subprocess
import urllib.request
import urllib.parse
import datetime as dt
from pathlib import Path

CONFIG = json.loads((Path(__file__).parent / "config.json").read_text())


# ── Weather ───────────────────────────────────────────────────────────────────

def get_weather() -> str:
    loc = CONFIG.get("location", "")
    if not loc or loc == "YOUR_CITY_OR_ZIP":
        return "⚠️ Set your city in config.json → location"
    location = urllib.parse.quote(loc)
    for fmt in ["4", "3"]:
        try:
            url = f"https://wttr.in/{location}?format={fmt}"
            req = urllib.request.Request(url, headers={"User-Agent": "curl/7.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                result = r.read().decode().strip()
            if result:
                return result
        except Exception:
            continue
    return "Weather temporarily unavailable"


# ── Calendar & Reminders (macOS AppleScript) ──────────────────────────────────

def get_calendar_events(target_date: dt.date) -> list[str]:
    date_str = target_date.strftime("%Y-%m-%d")
    script = f'''
    set targetDate to date "{target_date.strftime("%B %d, %Y")}"
    set endDate to targetDate + (86400 - 1)
    set eventList to {{}}
    tell application "Calendar"
        repeat with cal in calendars
            set events to (every event of cal whose start date >= targetDate and start date <= endDate)
            repeat with e in events
                set eventList to eventList & {{(summary of e) & " @ " & time string of (start date of e)}}
            end repeat
        end repeat
    end tell
    return eventList
    '''
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=15
        )
        if result.returncode == 0 and result.stdout.strip():
            raw = result.stdout.strip()
            items = [i.strip() for i in raw.split(",") if i.strip()]
            return items or ["No calendar events"]
        return ["No calendar events"]
    except Exception as e:
        return [f"Calendar unavailable ({e})"]


def get_reminders(target_date: dt.date) -> list[str]:
    date_str = target_date.strftime("%B %d, %Y")
    # Fetch all incomplete reminders with due dates, filter in Python to avoid timeout
    script = '''
    set reminderList to {}
    tell application "Reminders"
        set allLists to every list
        repeat with rl in allLists
            set items_ to (reminders of rl whose completed is false)
            repeat with r in items_
                try
                    set d to due date of r
                    set reminderList to reminderList & {(name of r) & "|" & (short date string of d)}
                on error
                    -- no due date, skip
                end try
            end repeat
        end repeat
    end tell
    return reminderList
    '''
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=20
        )
        if result.returncode != 0 or not result.stdout.strip():
            return ["No reminders (grant Reminders access in System Preferences → Privacy)"]
        items = []
        for entry in result.stdout.strip().split(","):
            entry = entry.strip()
            if "|" in entry:
                name, due = entry.split("|", 1)
                due = due.strip()
                target_str = target_date.strftime("%m/%d/%Y")
                if target_str in due or target_date.strftime("%-m/%-d/%Y") in due:
                    items.append(name.strip())
        return items or ["No reminders"]
    except Exception as e:
        return [f"Reminders unavailable ({e})"]


# ── News ──────────────────────────────────────────────────────────────────────

def get_news() -> list[str]:
    newsapi_key = CONFIG.get("newsapi_key", "")
    if newsapi_key:
        return _news_from_api(newsapi_key)
    return _news_from_rss()


def _news_from_api(key: str) -> list[str]:
    try:
        url = f"https://newsapi.org/v2/top-headlines?language=en&pageSize=6&apiKey={key}"
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read())
        return [f"• {a['title']}" for a in data.get("articles", [])[:6]]
    except Exception:
        return _news_from_rss()


def _news_from_rss() -> list[str]:
    headlines = []
    feeds = [
        ("BBC", "http://feeds.bbci.co.uk/news/world/rss.xml"),
        ("Reuters", "https://feeds.reuters.com/reuters/topNews"),
    ]
    for source, url in feeds:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                text = r.read().decode("utf-8", errors="ignore")
            import re
            titles = re.findall(r"<title><!\[CDATA\[(.*?)\]\]></title>", text)
            if not titles:
                titles = re.findall(r"<title>(.*?)</title>", text)
            for t in titles[1:4]:  # skip feed title
                headlines.append(f"• [{source}] {t.strip()}")
            if len(headlines) >= 6:
                break
        except Exception:
            continue
    return headlines or ["• News unavailable"]


# ── Markets ───────────────────────────────────────────────────────────────────

def get_crypto_prices() -> dict:
    ids = "bitcoin,ethereum,solana,bittensor"
    try:
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=usd&include_24hr_change=true"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except Exception as e:
        return {"error": str(e)}


def get_stock_futures() -> dict:
    symbols = {"S&P 500": "ES=F", "NASDAQ": "NQ=F", "DOW": "YM=F"}
    results = {}
    for name, sym in symbols.items():
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1m&range=1d"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read())
            meta = data["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice", 0)
            prev  = meta.get("previousClose", price)
            change_pct = ((price - prev) / prev * 100) if prev else 0
            results[name] = {"price": price, "change_pct": round(change_pct, 2)}
        except Exception as e:
            results[name] = {"error": str(e)}
    return results


# ── Bittensor Wallet ──────────────────────────────────────────────────────────

def get_wallet_balance(tao_usd_price: float) -> dict:
    try:
        import sys
        sys.path.insert(0, "/Users/chriskehl/data-universe")
        import bittensor as bt
        sub  = bt.subtensor(network="finney")
        meta = sub.metagraph(netuid=CONFIG["netuid"])
        hk   = CONFIG["bittensor_hotkey"]
        ck   = CONFIG["bittensor_coldkey"]

        # Free balance on coldkey
        balance = sub.get_balance(ck)
        free_tao = float(balance)

        # Staked balance
        stake = 0.0
        if hk in meta.hotkeys:
            uid   = meta.hotkeys.index(hk)
            stake = float(meta.S[uid])
            incentive = float(meta.I[uid])
            emission  = float(meta.E[uid])
            rank  = sorted(meta.I.tolist(), reverse=True).index(incentive) + 1
            total = len(meta.hotkeys)
        else:
            incentive = emission = 0.0
            rank = total = 0

        total_tao = free_tao + stake
        total_usd = total_tao * tao_usd_price
        return {
            "free_tao": round(free_tao, 4),
            "staked_tao": round(stake, 4),
            "total_tao": round(total_tao, 4),
            "total_usd": round(total_usd, 2),
            "incentive": round(incentive, 6),
            "rank": rank,
            "total_miners": total,
            "emission": round(emission, 6),
        }
    except Exception as e:
        return {"error": str(e)}
