import html
import json
import os
import re
from pathlib import Path

import feedparser
import requests

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
POSTS_PER_RUN = int(os.environ.get("POSTS_PER_RUN", "1"))

FEEDS = [
    "https://habr.com/ru/rss/news/",
    "https://lenta.ru/rss/news",
]

STATE_FILE = Path("posted.json")
MAX_SUMMARY = 300


def load_state() -> list:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return []


def save_state(links: list) -> None:
    STATE_FILE.write_text(
        json.dumps(links[-500:], ensure_ascii=False, indent=1), encoding="utf-8"
    )


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def collect_entries() -> list:
    entries = []
    for url in FEEDS:
        try:
            feed = feedparser.parse(url)
            entries.extend(feed.entries)
        except Exception as e:
            print(f"Не удалось прочитать {url}: {e}")
    entries.sort(key=lambda e: e.get("published_parsed") or (0,), reverse=True)
    return entries


def format_post(entry) -> str:
    title = html.escape(clean(entry.get("title", "")))
    summary = clean(entry.get("summary", ""))
    if len(summary) > MAX_SUMMARY:
        summary = summary[:MAX_SUMMARY].rsplit(" ", 1)[0] + "…"
    summary = html.escape(summary)
    link = html.escape(entry.get("link", ""), quote=True)
    parts = [f"<b>{title}</b>"]
    if summary:
        parts.append(summary)
    parts.append(f'<a href="{link}">Читать полностью</a>')
    return "\n\n".join(parts)


def send(text: str) -> None:
    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json={
            "chat_id": CHANNEL_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        },
        timeout=30,
    )
    r.raise_for_status()


def main() -> None:
    posted = load_state()
    sent = 0
    for entry in collect_entries():
        link = entry.get("link")
        if not link or link in posted:
            continue
        send(format_post(entry))
        posted.append(link)
        sent += 1
        print(f"Опубликовано: {entry.get('title')}")
        if sent >= POSTS_PER_RUN:
            break
    save_state(posted)
    if sent == 0:
        print("Новых новостей нет")


if __name__ == "__main__":
    main()
