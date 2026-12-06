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
POSTS_PER_RUN = int(os.environ.get("POSTS_PER_RUN", "1"))

SOURCE_NAME = "Настоящее Время"
FEEDS = [
    "https://www.currenttime.tv/api/zgbip_l-vomx-tpe-v_py",  # Новости
    # Дополнительно (уберите # чтобы включить):
    # "https://www.currenttime.tv/api/zkvmptl-vomx-tpejqvpr",  # Украина
    # "https://www.currenttime.tv/api/zp-iptl-vomx-tpe_y_pr",  # Кадры дня (видео)
]

MAX_AGE_HOURS = 6
MAX_SUMMARY = 300
CAPTION_LIMIT = 1000

STATE_FILE = Path("posted.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)"}
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")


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


def is_fresh(entry) -> bool:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return True
    age_hours = (time.time() - calendar.timegm(parsed)) / 3600
    return age_hours <= MAX_AGE_HOURS


def entry_time(entry):
    return entry.get("published_parsed") or entry.get("updated_parsed") or time.gmtime(0)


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
    fresh.sort(key=entry_time)  # от старых к новым
    return fresh


def format_post(entry, limit=CAPTION_LIMIT) -> str:
    title = re.sub(r"\s+", " ", html.unescape(entry.get("title", ""))).strip()
    summary = clean(entry.get("summary", ""))
    if title and summary.startswith(title):
        summary = summary[len(title):].strip()
    if len(summary) > MAX_SUMMARY:
        summary = summary[:MAX_SUMMARY].rsplit(" ", 1)[0] + "…"
    link = html.escape(entry.get("link", ""), quote=True)

    def build(with_summary: bool) -> str:
        parts = [f"<b>{html.escape(title)}</b>"]
        if with_summary and summary:
            parts.append(html.escape(summary))
        parts.append(f'<a href="{link}">Читать на сайте</a> · {html.escape(SOURCE_NAME)}')
        return "\n\n".join(parts)

    text = build(True)
    return text if len(text) <= limit else build(False)


def find_media(entry):
    """Ищет видео (mp4) и картинку в самой ленте."""
    candidates = []
    for enc in entry.get("enclosures", []):
        candidates.append((enc.get("href") or enc.get("url"), enc.get("type", "")))
    for m in entry.get("media_content", []):
        candidates.append((m.get("url"), m.get("type") or m.get("medium") or ""))
    for m in entry.get("media_thumbnail", []):
        candidates.append((m.get("url"), "image/"))

    video = image = None
    for url, typ in candidates:
        if not url:
            continue
        path = url.lower().split("?")[0]
        if typ.startswith("video") or path.endswith(".mp4"):
            video = video or url
        elif typ.startswith("image") or path.endswith(IMG_EXT):
            image = image or url

    if not image:
        body = "".join(c.get("value", "") for c in entry.get("content", []))
        body += entry.get("summary", "")
        m = re.search(r'<img[^>]+src=["\']([^"\']+)', body)
        if m:
            image = html.unescape(m.group(1))
    return video, image


def scrape_page_media(url: str):
    """Запасной вариант: берёт og:image / og:video со страницы статьи."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"Страница статьи не открылась: {type(e).__name__}")
        return None, None
    page = r.text

    def og(prop: str):
        p = re.escape(prop)
        for pattern in (
            rf'<meta[^>]+property=["\']{p}["\'][^>]+content=["\']([^"\']+)',
            rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']{p}["\']',
        ):
            m = re.search(pattern, page, re.I)
            if m:
                return html.unescape(m.group(1))
        return None

    image = og("og:image")
    video = og("og:video") or og("og:video:url")
    if video and ".mp4" not in video.lower().split("?")[0]:
        video = None
    return video, image


def telegram(method: str, **payload) -> bool:
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
            json=payload,
            timeout=120,
        )
    except Exception as e:
        print(f"{method}: сетевая ошибка {type(e).__name__}")
        return False
    if r.ok:
        return True
    try:
        desc = r.json().get("description", r.status_code)
    except Exception:
        desc = r.status_code
    print(f"{method}: ошибка Telegram — {desc}")
    return False


def publish(entry) -> bool:
    caption = format_post(entry)
    video, image = find_media(entry)
    scraped = False

    if not video and not image:
        video, image = scrape_page_media(entry.get("link", ""))
        scraped = True

    if video and telegram(
        "sendVideo",
        chat_id=CHANNEL_ID,
        video=video,
        caption=caption,
        parse_mode="HTML",
        supports_streaming=True,
    ):
        return True

    if not image and not scraped:
        _, image = scrape_page_media(entry.get("link", ""))

    if image and telegram(
        "sendPhoto",
        chat_id=CHANNEL_ID,
        photo=image,
        caption=caption,
        parse_mode="HTML",
    ):
        return True

    return telegram(
        "sendMessage",
        chat_id=CHANNEL_ID,
        text=format_post(entry, limit=4000),
        parse_mode="HTML",
        disable_web_page_preview=False,
    )


def main() -> None:
    posted = load_state()
    sent = 0
    for entry in collect_entries():
        link = entry.get("link")
        if not link or link in posted:
            continue
        if publish(entry):
            posted.append(link)
            sent += 1
            print(f"Опубликовано: {entry.get('title')}")
            if sent >= POSTS_PER_RUN:
                break
        else:
            print(f"Не удалось опубликовать: {entry.get('title')}")
    save_state(posted)
    if sent == 0:
        print("Новых новостей нет")


if __name__ == "__main__":
    main()
