#!/usr/bin/env python3
import argparse
import logging
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
SCRIPT_DIR = Path(__file__).parent
TOKEN_PATH = SCRIPT_DIR / "token.json"
CREDS_PATH = SCRIPT_DIR / "credentials.json"
LOG_PATH = SCRIPT_DIR / "gmail_checker.log"

logging.basicConfig(
    filename=str(LOG_PATH),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def get_service():
    creds = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CREDS_PATH.exists():
                msg = "ERROR: credentials.json not found. See README for setup."
                print(msg)
                logging.error(msg)
                sys.exit(1)
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_PATH), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds)


def get_daily_range() -> tuple[datetime, datetime]:
    """
    Daily 4pm AEST run logic:
      Monday  → window is Fri 17:00 to Mon 16:00
      Tue–Fri → window is yesterday 16:00 to today 16:00
    """
    now = datetime.now()
    end_dt = now.replace(hour=16, minute=0, second=0, microsecond=0)
    weekday = now.weekday()  # 0=Mon … 6=Sun

    if weekday == 0:  # Monday
        last_friday = now - timedelta(days=3)
        start_dt = last_friday.replace(hour=17, minute=0, second=0, microsecond=0)
    else:
        yesterday = now - timedelta(days=1)
        start_dt = yesterday.replace(hour=16, minute=0, second=0, microsecond=0)

    return start_dt, end_dt


def business_days_since(dt: datetime) -> int:
    today = date.today()
    d = dt.date()
    count = 0
    current = d
    while current < today:
        current += timedelta(days=1)
        if current.weekday() < 5:
            count += 1
    return count


def get_header(headers, name: str) -> str:
    for h in headers:
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def thread_url(thread_id: str) -> str:
    return f"https://mail.google.com/mail/u/0/#all/{thread_id}"


def fetch_threads(service, query: str, max_results: int = 500) -> list:
    threads = []
    page_token = None
    while True:
        kwargs = {
            "userId": "me",
            "q": query,
            "maxResults": min(max_results - len(threads), 100),
        }
        if page_token:
            kwargs["pageToken"] = page_token
        resp = service.users().threads().list(**kwargs).execute()
        threads.extend(resp.get("threads", []))
        page_token = resp.get("nextPageToken")
        if not page_token or len(threads) >= max_results:
            break
    return threads


def get_thread_messages(service, thread_id: str) -> list:
    thread = service.users().threads().get(
        userId="me",
        id=thread_id,
        format="metadata",
        metadataHeaders=["From", "To", "Cc", "Subject", "Date"],
    ).execute()
    return thread.get("messages", [])


def msg_dt(msg) -> datetime:
    return datetime.fromtimestamp(int(msg["internalDate"]) / 1000)


def check_missed_inbox(service, my_email: str, start_dt: datetime, end_dt: datetime) -> list:
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    query = f"label:INBOX after:{start_ts} before:{end_ts}"
    thread_list = fetch_threads(service, query)
    missed = []
    start_ms = start_ts * 1000
    end_ms = end_ts * 1000

    for t in thread_list:
        messages = get_thread_messages(service, t["id"])
        if not messages:
            continue

        # Only care about threads that received a non-me message in the window
        inbound_in_window = [
            m for m in messages
            if start_ms <= int(m["internalDate"]) <= end_ms
            and my_email.lower() not in get_header(m["payload"]["headers"], "From").lower()
        ]
        if not inbound_in_window:
            continue

        # Check if I replied at any point in this thread
        i_replied = any(
            my_email.lower() in get_header(m["payload"]["headers"], "From").lower()
            for m in messages
        )
        if not i_replied:
            first_inbound = min(inbound_in_window, key=lambda m: int(m["internalDate"]))
            headers = first_inbound["payload"]["headers"]
            missed.append({
                "subject": get_header(headers, "Subject") or "(no subject)",
                "from": get_header(headers, "From"),
                "date": msg_dt(first_inbound).strftime("%Y-%m-%d %H:%M"),
                "url": thread_url(t["id"]),
            })
    return missed


def check_awaiting_reply(
    service, my_email: str, start_dt: datetime, end_dt: datetime, min_biz_days: int = 3
) -> list:
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    query = f"label:SENT after:{start_ts} before:{end_ts}"
    thread_list = fetch_threads(service, query)
    awaiting = []
    start_ms = start_ts * 1000

    for t in thread_list:
        messages = get_thread_messages(service, t["id"])
        if not messages:
            continue

        # Find messages I sent in the window
        my_msgs_in_window = [
            m for m in messages
            if start_ms <= int(m["internalDate"])
            and my_email.lower() in get_header(m["payload"]["headers"], "From").lower()
        ]
        if not my_msgs_in_window:
            continue

        last_sent = max(my_msgs_in_window, key=lambda m: int(m["internalDate"]))
        last_sent_dt = msg_dt(last_sent)

        # Check if anyone replied after my last sent message
        replies_after = [
            m for m in messages
            if int(m["internalDate"]) > int(last_sent["internalDate"])
            and my_email.lower() not in get_header(m["payload"]["headers"], "From").lower()
        ]
        if replies_after:
            continue

        biz_days = business_days_since(last_sent_dt)
        if biz_days >= min_biz_days:
            headers = last_sent["payload"]["headers"]
            awaiting.append({
                "subject": get_header(headers, "Subject") or "(no subject)",
                "to": get_header(headers, "To"),
                "sent_date": last_sent_dt.strftime("%Y-%m-%d %H:%M"),
                "biz_days": biz_days,
                "url": thread_url(t["id"]),
            })
    return awaiting


def send_notification(missed: list, awaiting: list):
    total = len(missed) + len(awaiting)
    if total == 0:
        body = "Inbox is all caught up!"
        title = "Gmail Checker — All clear"
    else:
        parts = []
        if missed:
            parts.append(f"{len(missed)} unreplied")
        if awaiting:
            parts.append(f"{len(awaiting)} awaiting response")
        body = ", ".join(parts)
        title = f"Gmail: {total} email{'s' if total != 1 else ''} need attention"

    subprocess.run(
        ["osascript", "-e", f'display notification "{body}" with title "{title}"'],
        capture_output=True,
    )


def print_terminal(missed: list, awaiting: list, start_dt: datetime, end_dt: datetime):
    BOLD = "\033[1m"
    RESET = "\033[0m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    CYAN = "\033[96m"

    window = f"{start_dt.strftime('%a %b %d %H:%M')} → {end_dt.strftime('%a %b %d %H:%M')}"
    print(f"\n{BOLD}Window: {window}{RESET}")

    print(f"\n{BOLD}{'='*60}{RESET}")
    print(f"{BOLD}{RED}RECEIVED — NEVER REPLIED ({len(missed)}){RESET}")
    print(f"{BOLD}{'='*60}{RESET}")
    for i, e in enumerate(missed, 1):
        print(f"\n{BOLD}[{i}] {e['subject']}{RESET}")
        print(f"  From : {e['from']}")
        print(f"  Date : {e['date']}")
        print(f"  Link : {CYAN}{e['url']}{RESET}")
    if not missed:
        print("  (none)")

    print(f"\n{BOLD}{'='*60}{RESET}")
    print(f"{BOLD}{YELLOW}SENT — AWAITING REPLY ({len(awaiting)}){RESET}")
    print(f"{BOLD}{'='*60}{RESET}")
    for i, e in enumerate(awaiting, 1):
        print(f"\n{BOLD}[{i}] {e['subject']}{RESET}")
        print(f"  To       : {e['to']}")
        print(f"  Sent     : {e['sent_date']}")
        print(f"  Biz days : {e['biz_days']}")
        print(f"  Link     : {CYAN}{e['url']}{RESET}")
    if not awaiting:
        print("  (none)")
    print()


def write_html(missed: list, awaiting: list, start_dt: datetime, end_dt: datetime, output_path: str):
    window_label = f"{start_dt.strftime('%a %d %b %H:%M')} → {end_dt.strftime('%a %d %b %H:%M')}"

    def row_missed(e):
        return (
            f"<tr><td>{e['date']}</td>"
            f"<td>{e['from']}</td>"
            f"<td><a href='{e['url']}' target='_blank'>{e['subject']}</a></td></tr>"
        )

    def row_awaiting(e):
        return (
            f"<tr><td>{e['sent_date']}</td>"
            f"<td>{e['to']}</td>"
            f"<td><a href='{e['url']}' target='_blank'>{e['subject']}</a></td>"
            f"<td style='text-align:center'>{e['biz_days']}</td></tr>"
        )

    missed_rows = "\n".join(row_missed(e) for e in missed) if missed else "<tr><td colspan='3' style='color:#888'>None — all caught up!</td></tr>"
    awaiting_rows = "\n".join(row_awaiting(e) for e in awaiting) if awaiting else "<tr><td colspan='4' style='color:#888'>None</td></tr>"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Gmail Missed Reply — {date.today()}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; max-width: 1100px; margin: 40px auto; padding: 0 20px; color: #333; }}
  h1 {{ font-size: 1.4rem; color: #1a1a1a; margin-bottom: 4px; }}
  h2 {{ font-size: 1.1rem; margin-top: 2rem; padding: 8px 12px; border-radius: 6px; }}
  h2.missed {{ background: #fde8e8; color: #c0392b; }}
  h2.awaiting {{ background: #fef9e7; color: #9b5900; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
  th {{ background: #f5f5f5; text-align: left; padding: 8px 10px; font-size: 0.82rem; border-bottom: 2px solid #ddd; }}
  td {{ padding: 8px 10px; font-size: 0.9rem; border-bottom: 1px solid #eee; vertical-align: top; word-break: break-word; }}
  a {{ color: #1a73e8; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .meta {{ color: #888; font-size: 0.8rem; margin: 0 0 1.5rem; }}
</style>
</head>
<body>
<h1>Gmail Missed Reply Report</h1>
<p class="meta">Generated: {datetime.now().strftime("%Y-%m-%d %H:%M")} &nbsp;|&nbsp; Window: {window_label}</p>

<h2 class="missed">Received — Never Replied ({len(missed)})</h2>
<table>
  <thead><tr><th>Date</th><th>From</th><th>Subject</th></tr></thead>
  <tbody>{missed_rows}</tbody>
</table>

<h2 class="awaiting">Sent — Awaiting Reply ({len(awaiting)})</h2>
<table>
  <thead><tr><th>Sent</th><th>To</th><th>Subject</th><th>Biz Days</th></tr></thead>
  <tbody>{awaiting_rows}</tbody>
</table>
</body>
</html>"""

    Path(output_path).write_text(html, encoding="utf-8")
    print(f"HTML report: {output_path}")


def parse_args():
    parser = argparse.ArgumentParser(description="Find missed Gmail replies.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--daily",
        action="store_true",
        help="Daily mode: auto-sets window (Mon=Fri 17:00→Mon 16:00, else yesterday 16:00→today 16:00)",
    )
    mode.add_argument("--days", type=int, default=30, help="Look back N days (default: 30)")
    mode.add_argument("--from", dest="from_date", metavar="YYYY-MM-DD", help="Explicit start date")
    parser.add_argument("--to", dest="to_date", metavar="YYYY-MM-DD", default=None, help="Explicit end date (default: today)")
    parser.add_argument(
        "--output",
        default=str(SCRIPT_DIR / "missed_replies.html"),
        help="HTML output path",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    if args.daily:
        start_dt, end_dt = get_daily_range()
        min_biz_days = 0  # show all unanswered, not just 3+ days old
    elif args.from_date:
        start_dt = datetime.strptime(args.from_date, "%Y-%m-%d")
        end_dt = (
            datetime.strptime(args.to_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            if args.to_date
            else datetime.now()
        )
        min_biz_days = 3
    else:
        today = datetime.now()
        start_dt = (today - timedelta(days=args.days)).replace(hour=0, minute=0, second=0)
        end_dt = today
        min_biz_days = 3

    print(f"Window: {start_dt.strftime('%Y-%m-%d %H:%M')} → {end_dt.strftime('%Y-%m-%d %H:%M')}")
    logging.info("Run started. Window: %s → %s", start_dt, end_dt)

    service = get_service()
    profile = service.users().getProfile(userId="me").execute()
    my_email = profile["emailAddress"]
    print(f"Signed in as: {my_email}\n")
    logging.info("Signed in as: %s", my_email)

    print("Scanning received threads ...")
    missed = check_missed_inbox(service, my_email, start_dt, end_dt)

    print("Scanning sent threads ...")
    awaiting = check_awaiting_reply(service, my_email, start_dt, end_dt, min_biz_days)

    logging.info("Results: %d missed, %d awaiting", len(missed), len(awaiting))

    print_terminal(missed, awaiting, start_dt, end_dt)
    write_html(missed, awaiting, start_dt, end_dt, args.output)

    if args.daily:
        send_notification(missed, awaiting)
        subprocess.run(["open", args.output])  # open report in browser


if __name__ == "__main__":
    main()
