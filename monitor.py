"""Checks the Twisted Frequency ticket page and sends a Telegram alert
when any "(Main Site)" ticket tier stops showing "Sold out"."""
import json
import os
import re
import sys
from pathlib import Path

import requests
from bs4 import BeautifulSoup

URL = ("https://tickets.twistedfrequency.nz/en/Twisted-Frequency-2027-1017"
       "?redirectDomain=tickets.twistedfrequency.nz&origin=whitelabel")
WANT = "(main site)"
# Tiers to alert on when they SELL OUT (exact names as on the page).
WATCH_SELLOUT = ["Second to Last (Quiet Camping)"]
# Anything that looks like a ticket name; used to find each ticket's "card".
NAME_RE = re.compile(r"\((?:Main Site|Quiet Camping)\)|Vehicle Pass|Koha:", re.I)
STATE_FILE = Path("state.json")
ERRORS_BEFORE_ALERT = 3  # ~15 min of failures before warning you
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept-Language": "en-NZ,en;q=0.9",
}


def fetch():
    r = requests.get(URL, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.text


def parse(html):
    """Return {ticket name: is_sold_out}."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    status = {}
    for node in soup.find_all(string=NAME_RE):
        name = " ".join(node.split())
        if len(name) > 80:  # a description mentioning a ticket, not a title
            continue
        # Climb to the biggest element that still contains only this one ticket.
        card = node.parent
        while card.parent is not None and len(NAME_RE.findall(card.parent.get_text(" "))) <= 1:
            card = card.parent
        sold_out = "sold out" in card.get_text(" ").lower()
        status[name] = status.get(name, False) or sold_out
    return status


def send(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("[no Telegram credentials] would send:\n" + text)
        return
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text,
                            "disable_web_page_preview": "true"}, timeout=20)
    r.raise_for_status()


def main():
    if "--test" in sys.argv:
        send("✅ Ticket monitor test message. Telegram is set up correctly.")
        return

    prev = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    prev_available = prev.get("available", [])
    prev_errors = prev.get("error_count", 0)

    try:
        status = parse(fetch())
        for name, sold in sorted(status.items()):
            print(f"{'sold out ' if sold else 'AVAILABLE'}  {name}")
        main_site = {n: s for n, s in status.items() if WANT in n.lower()}
        if not main_site:
            raise RuntimeError("no Main Site tickets found on the page (layout may have changed)")
        available = sorted(n for n, s in main_site.items() if not s)
        sold_out_watch = sorted(n for n in WATCH_SELLOUT if status.get(n) is True)
        state = {"available": available, "sold_out_watch": sold_out_watch,
                 "error_count": 0, "last_error": None}
    except Exception as e:  # noqa: BLE001
        print("ERROR:", e)
        state = {"available": prev_available,
                 "sold_out_watch": prev.get("sold_out_watch", []),
                 "error_count": prev_errors + 1,
                 "last_error": str(e)[:300]}

    if state["error_count"] == ERRORS_BEFORE_ALERT:
        send(f"⚠️ Ticket monitor can't read the page ({state['error_count']} tries in a row):\n"
             f"{state['last_error']}\n\n{URL}")
    elif state["error_count"] == 0 and prev_errors >= ERRORS_BEFORE_ALERT:
        send("✅ Ticket monitor is reading the page again.")

    if state["error_count"] == 0:
        new = [n for n in state["available"] if n not in prev_available]
        if new:
            send("🎟️ MAIN SITE TICKETS AVAILABLE:\n" + "\n".join(new) + f"\n\nGo now: {URL}")
        newly_sold = [n for n in state["sold_out_watch"]
                      if n not in prev.get("sold_out_watch", [])]
        if newly_sold:
            send("🔴 Just sold out:\n" + "\n".join(newly_sold) + f"\n\n{URL}")

    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


if __name__ == "__main__":
    main()
