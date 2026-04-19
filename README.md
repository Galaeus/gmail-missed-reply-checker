# Gmail Missed Reply Checker

A Python script that scans your Gmail and surfaces emails you haven't replied to, plus emails you sent that haven't received a response. Runs automatically at 4:00 PM AEST Mon–Fri and delivers a macOS notification + HTML report.

---

## What it flags

| Category | Logic |
|---|---|
| **Received — Never Replied** | Emails in your inbox where you haven't sent any reply in that thread |
| **Sent — Awaiting Reply** | Emails you sent where the other party hasn't responded (3+ business days in manual mode; any time in daily mode) |

**Monday special rule:** The 4 PM Monday run captures the full Fri 5:00 PM → Mon 4:00 PM window so nothing slips through the weekend.

---

## Setup

### 1. Google Cloud credentials (one-time)

1. Go to [console.cloud.google.com](https://console.cloud.google.com) and create a project
2. Enable the **Gmail API** (`APIs & Services → Library → Gmail API`)
3. Go to `APIs & Services → Credentials → Create Credentials → OAuth 2.0 Client ID`
   - Application type: **Desktop app**
4. Download the JSON file and save it as `credentials.json` in this folder
5. Go to `APIs & Services → OAuth consent screen` and add your work Gmail as a **test user**

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. First run (triggers OAuth browser login)

```bash
python3 gmail_checker.py --days 7
```

A browser window opens for OAuth consent. After approving, `token.json` is saved and future runs are silent.

---

## Usage

```bash
# Last 30 days (default)
python3 gmail_checker.py

# Last N days
python3 gmail_checker.py --days 14

# Specific date range
python3 gmail_checker.py --from 2026-04-01 --to 2026-04-19

# Daily mode (same logic as the scheduled run)
python3 gmail_checker.py --daily

# Custom HTML output path
python3 gmail_checker.py --days 7 --output ~/Desktop/report.html
```

Output: colour-coded terminal summary + `missed_replies.html` with clickable Gmail links.

---

## Automatic daily scheduling (macOS)

Fires Mon–Fri at 4:00 PM using your Mac's local clock (AEST/AEDT).

```bash
# Make the wrapper executable
chmod +x run_daily.sh

# Install and activate the launchd job
cp com.gmail-checker.daily.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.gmail-checker.daily.plist
```

You'll receive a macOS notification at 4 PM and the HTML report opens automatically in your browser.

**Stop the scheduler:**
```bash
launchctl unload ~/Library/LaunchAgents/com.gmail-checker.daily.plist
```

**Logs:** `gmail_checker.log` in this folder.

---

## Files

| File | Purpose |
|---|---|
| `gmail_checker.py` | Main script |
| `run_daily.sh` | Shell wrapper called by launchd |
| `com.gmail-checker.daily.plist` | macOS launchd job definition |
| `requirements.txt` | Python dependencies |
| `credentials.json` | OAuth client secret — **not committed** |
| `token.json` | OAuth access token — **not committed** |
| `missed_replies.html` | Generated report — **not committed** |
