"""
chris_clawd — builds and sends Telegram report
Usage:
  python send_report.py morning   # 4:30 AM — today's events
  python send_report.py nightly   # 10:00 PM — tomorrow's events
"""

import sys
import json
import datetime as dt
from pathlib import Path
import urllib.request
import urllib.parse

sys.path.insert(0, str(Path(__file__).parent))
from fetchers import (
    get_weather, get_calendar_events, get_reminders,
    get_news, get_crypto_prices, get_stock_futures, get_wallet_balance,
    CONFIG,
)

REPORT_TYPE = sys.argv[1] if len(sys.argv) > 1 else "morning"


def arrow(pct: float) -> str:
    return "🟢 ▲" if pct >= 0 else "🔴 ▼"


def fmt_change(pct: float) -> str:
    return f"{arrow(pct)} {abs(pct):.2f}%"


def build_report(report_type: str) -> str:
    now   = dt.datetime.now()
    today = now.date()
    event_date = today if report_type == "morning" else today + dt.timedelta(days=1)
    day_label  = "Today" if report_type == "morning" else "Tomorrow"
    header_emoji = "🌅" if report_type == "morning" else "🌙"

    lines = []

    # Header
    lines.append(f"{header_emoji} <b>chris_clawd {'Morning' if report_type == 'morning' else 'Nightly'} Brief</b>")
    lines.append(f"📅 {now.strftime('%A, %B %d %Y  %I:%M %p')}")
    lines.append("")

    # 1. Weather
    lines.append("☁️ <b>Weather — Brandenburg, KY</b>")
    lines.append(f"<code>{get_weather()}</code>")
    lines.append("")

    # 2. Calendar & Reminders
    lines.append(f"📆 <b>{day_label}'s Calendar</b>")
    events = get_calendar_events(event_date)
    for e in events:
        lines.append(f"  • {e}")
    lines.append("")
    lines.append(f"🔔 <b>{day_label}'s Reminders</b>")
    reminders = get_reminders(event_date)
    for r in reminders:
        lines.append(f"  • {r}")
    lines.append("")

    # 3. News
    lines.append("📰 <b>Top Headlines</b>")
    for h in get_news():
        lines.append(f"  {h}")
    lines.append("")

    # 4. Stock Futures
    lines.append("📈 <b>Market Futures</b>")
    futures = get_stock_futures()
    for name, data in futures.items():
        if "error" in data:
            lines.append(f"  • {name}: unavailable")
        else:
            lines.append(f"  • {name}: ${data['price']:,.0f}  {fmt_change(data['change_pct'])}")
    lines.append("")

    # 5. Crypto Prices
    lines.append("🪙 <b>Crypto Prices</b>")
    crypto = get_crypto_prices()
    labels = {
        "bitcoin":    ("BTC",  "₿"),
        "ethereum":   ("ETH",  "Ξ"),
        "solana":     ("SOL",  "◎"),
        "bittensor":  ("TAO",  "τ"),
    }
    tao_price = 0.0
    for cg_id, (sym, icon) in labels.items():
        data = crypto.get(cg_id, {})
        if "error" in crypto:
            lines.append(f"  • {sym}: unavailable")
        elif data:
            price = data.get("usd", 0)
            chg   = data.get("usd_24h_change", 0) or 0
            if cg_id == "bittensor":
                tao_price = price
            lines.append(f"  • {icon} {sym}: ${price:,.2f}  {fmt_change(chg)}")
        else:
            lines.append(f"  • {sym}: unavailable")
    lines.append("")

    # 6. Bittensor Wallet
    lines.append("⛏️ <b>data_clawd Wallet (SN13)</b>")
    wallet = get_wallet_balance(tao_price)
    if "error" in wallet:
        lines.append(f"  • Unavailable: {wallet['error']}")
    else:
        lines.append(f"  • Balance: {wallet['free_tao']} τ free + {wallet['staked_tao']} τ staked")
        lines.append(f"  • Total: {wallet['total_tao']} τ  ≈  <b>${wallet['total_usd']:,.2f} USD</b>")
        if wallet.get("rank"):
            lines.append(f"  • Miner rank: {wallet['rank']}/{wallet['total_miners']}  |  Incentive: {wallet['incentive']}")
    lines.append("")
    lines.append("─────────────────────")
    lines.append("<i>data_clawd by chris_clawd</i>")

    return "\n".join(lines)


def send_telegram(message: str):
    import os
    token   = os.getenv("TELEGRAM_BOT_TOKEN", CONFIG.get("telegram_bot_token", ""))
    chat_id = os.getenv("TELEGRAM_CHAT_ID", CONFIG.get("telegram_chat_id", ""))
    if not token or not chat_id or token == "YOUR_BOT_TOKEN_HERE" or chat_id == "YOUR_CHAT_ID_HERE":
        print("⚠️  Telegram not configured. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID environment variables")
        print("\n--- REPORT PREVIEW ---\n")
        # Strip markdown for plain preview
        print(message.replace("*", "").replace("`", "").replace("_", ""))
        return
    url  = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id":    chat_id,
        "text":       message,
        "parse_mode": "Markdown",
    }).encode()
    try:
        with urllib.request.urlopen(url, data=data, timeout=15) as r:
            resp = json.loads(r.read())
        if resp.get("ok"):
            print(f"✅ {REPORT_TYPE.capitalize()} report sent to Telegram.")
        else:
            print(f"❌ Telegram error: {resp}")
    except Exception as e:
        print(f"❌ Failed to send: {e}")


if __name__ == "__main__":
    print(f"Building {REPORT_TYPE} report...")
    report = build_report(REPORT_TYPE)
    send_telegram(report)
