import calendar
import html
import json
import os
import re
import time
from pathlib import Path

import feedparser
import requests

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
POSTS_PER_RUN = int(os.environ.get("POSTS_PER_RUN", "5"))

FEEDS = [
    "https://www.currenttime.tv/api/zgbip_l-vomx-tpe-v_py",  # Новости
]

MAX_AGE_HOURS = 6
MAX_SUMMARY = 500

STATE_FILE = Path("posted.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"}


def load_state() -> list:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return []


def save_state(keys: list) -> None:
    STATE_FILE.write_text(
        json.dumps(keys[-500:], ensure_ascii=False, indent=1), encoding="utf-8"
    )


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def entry_key(entry):
    return entry.get("link") or entry.get("id")


def entry_time(entry):
    return entry.get("published_parsed") or entry.get("updated_parsed") or time.gmtime(0)


def is_fresh(entry) -> bool:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return True
    return (time.time() - calendar.timegm(parsed)) / 3600 <= MAX_AGE_HOURS


def collect_entries() -> list:
    entries = []
    for url in FEEDS:
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            r.raise_for_status()
            feed = feedparser.parse(r.content)
            print(f"Лента загружена, записей: {len(feed.entries)}")
            entries.extend(feed.entries)
        except Exception as e:
            print(f"Не удалось прочитать ленту: {type(e).__name__}")
    fresh = [e for e in entries if is_fresh(e)]
    fresh.sort(key=entry_time)
    return fresh


def format_post(entry) -> str:
    title = re.sub(r"\s+", " ", html.unescape(entry.get("title", ""))).strip()
    summary = clean(entry.get("summary", ""))
    if title and summary.startswith(title):
        summary = summary[len(title):].strip()
    if summary == title:
        summary = ""
    if len(summary) > MAX_SUMMARY:
        summary = summary[:MAX_SUMMARY].rsplit(" ", 1)[0] + "…"
    parts = [f"<b>{html.escape(title)}</b>"]
    if summary:
        parts.append(html.escape(summary))
    return "\n\n".join(parts)


def send(text: str) -> bool:
    for _ in range(3):
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": CHANNEL_ID,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=30,
            )
        except Exception as e:
            print(f"Сетевая ошибка: {type(e).__name__}")
            time.sleep(3)
            continue
        if r.ok:
            return True
        try:
            data = r.json()
        except Exception:
            data = {}
        if r.status_code == 429:
            wait = data.get("parameters", {}).get("retry_after", 5)
            time.sleep(min(int(wait), 30))
            continue
        print(f"Ошибка Telegram: {data.get('description', r.status_code)}")
        return False
    return False


def main() -> None:
    posted = load_state()
    sent = 0
    for entry in collect_entries():
        key = entry_key(entry)
        if not key or key in posted:
            continue
        if not entry.get("title", "").strip():
            continue
        if send(format_post(entry)):
            posted.append(key)
            sent += 1
            print(f"Опубликовано: {entry.get('title')}")
            if sent >= POSTS_PER_RUN:
                break
            time.sleep(1)
        else:
            print(f"Не удалось опубликовать: {entry.get('title')}")
            break
    save_state(posted)
    if sent == 0:
        print("Новых новостей нет")


if __name__ == "__main__":
    main()
