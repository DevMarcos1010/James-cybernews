"""James: a low-noise cybersecurity news briefing bot for Telegram."""

from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import http.client
import html
import json
import logging
import os
import re
from urllib.parse import urlsplit
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from telegram import Update
from telegram.ext import Application, ApplicationHandlerStop, CommandHandler, ContextTypes, TypeHandler

from access_control import is_authorized, parse_allowed_user_ids
from model_fallback import should_try_fallback
from schedule_config import parse_briefing_hours
from state_data import normalize_state, save_state_file
from state_paths import get_state_path
from telegram_messages import format_story_message
from feed_sources import FEEDS, MAX_FEED_BYTES, is_configured_feed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("james")
PROJECT_DIR = Path(__file__).resolve().parent
ENV_FILE = PROJECT_DIR / "gemini.env"
if not ENV_FILE.is_file():
    ENV_FILE = PROJECT_DIR / ".env"
load_dotenv(ENV_FILE)

TOPICS = {
    "breaches": ["breach", "data leak", "leaked", "exposed", "compromis", "stolen data", "vazamento", "violação"],
    "ransomware": ["ransomware", "extortion", "ransom", "seized", "cryptolocker"],
    "threats": ["zero-day", "zero day", "actively exploited", "apt", "cyberattack", "campaign", "vulnerability", "exploit", "cve-"],
    "policy": ["cisa", "government", "sanction", "law", "regulation", "fine", "legislation"],
    "research": ["research", "discovered", "proof-of-concept", "security flaw", "researchers"],
}
DEFAULT_PREFERENCES = {"topics": ["threats", "breaches"], "language": "Português"}


@dataclass
class Story:
    title: str
    link: str
    source: str
    description: str
    published: str
    uid: str
    score: int = 0


STATE_DIR = Path(__file__).resolve().parent / "data"
STATE_PATH = get_state_path(STATE_DIR, os.getenv("STATE_FILE", "james_state.json"))
state: dict = {"chats": {}, "sent": {}}


def load_state() -> None:
    global state
    if STATE_PATH.exists():
        try:
            state = normalize_state(json.loads(STATE_PATH.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            log.exception("Could not read state file; starting with empty state")
            state = {"chats": {}, "sent": {}}


def save_state() -> None:
    save_state_file(STATE_PATH, state)


def get_chat(chat_id: int) -> dict:
    key = str(chat_id)
    if key not in state["chats"]:
        state["chats"][key] = deepcopy(DEFAULT_PREFERENCES)
        save_state()
    return state["chats"][key]


def clean_text(value: str) -> str:
    return re.sub(r"<[^>]+>", " ", html.unescape(value or "")).strip()


def parse_feed(source: str, url: str) -> list[Story]:
    if not is_configured_feed(source, url):
        log.warning("Ignoring unconfigured or insecure feed source %s", source)
        return []
    parsed_url = urlsplit(url)
    connection = http.client.HTTPSConnection(parsed_url.hostname, parsed_url.port or 443, timeout=20)
    try:
        path = parsed_url.path or "/"
        if parsed_url.query:
            path = f"{path}?{parsed_url.query}"
        connection.request("GET", path, headers={"User-Agent": "JamesCyberBriefing/1.0"})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError(f"Feed returned HTTP {response.status}")
        feed_data = response.read(MAX_FEED_BYTES + 1)
        if len(feed_data) > MAX_FEED_BYTES:
            raise ValueError(f"Feed exceeds {MAX_FEED_BYTES} bytes")
        root = ET.fromstring(feed_data)
    except (OSError, ET.ParseError, DefusedXmlException, ValueError) as exc:
        log.warning("Feed %s unavailable: %s", source, exc)
        return []
    finally:
        connection.close()
    stories: list[Story] = []
    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title", ""))
        link = item.findtext("link", "").strip()
        desc = clean_text(item.findtext("description", ""))
        published = item.findtext("pubDate", "")
        uid = item.findtext("guid", "") or link or title
        if title and link:
            stories.append(Story(title, link, source, desc[:1800], published, uid))
    # Atom feeds use a namespace; support the common representation too.
    if not stories:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for item in root.findall("a:entry", ns):
            title = clean_text(item.findtext("a:title", "", ns))
            link_node = item.find("a:link", ns)
            link = (link_node.get("href", "") if link_node is not None else "")
            desc = clean_text(item.findtext("a:summary", "", ns) or item.findtext("a:content", "", ns))
            published = item.findtext("a:published", "", ns) or item.findtext("a:updated", "", ns)
            if title and link:
                stories.append(Story(title, link, source, desc[:1800], published, link))
    return stories


def relevance(story: Story, preferred: list[str]) -> int:
    text = (story.title + " " + story.description).lower()
    score = 0
    for topic in preferred:
        score += sum(2 if word in story.title.lower() else 1 for word in TOPICS.get(topic, []) if word in text)
    # Give weight to unusually consequential incident language.
    score += 2 * sum(term in text for term in ("critical", "nationwide", "millions", "government", "zero-day", "zero day"))
    return score


async def fetch_stories() -> list[Story]:
    # Feed requests are blocking I/O, so keep them off Telegram's event loop.
    results = await asyncio.gather(*(asyncio.to_thread(parse_feed, name, url) for name, url in FEEDS))
    return [story for group in results for story in group]


async def write_briefing(client, story: Story, language: str) -> str:
    primary_model = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
    fallback_model = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash")
    contents = (
        f"Language: {language}\nPublisher: {story.source}\nHeadline: {story.title}\n"
        f"Published: {story.published}\nArticle snippet: {story.description}"
    )
    config = genai.types.GenerateContentConfig(
        system_instruction="\n".join((
            "You are James, a cybersecurity news editor. Explain the supplied cybersecurity news to a reader with basic computer knowledge who is not a cybersecurity professional.",
            "Answer: What happened? Who or what is affected? Why does it matter?",
            "Rules:",
            "- Use only the supplied publisher, headline, date, and article excerpt; do not imply you read the full article.",
            "- Never invent facts or make unsupported assumptions.",
            "- Explain technical terms in simple language.",
            "- Focus on the most important information; avoid repetition and sensationalism.",
            "- Leave unknown details out rather than guessing.",
            "- Write in the requested language.",
            "- Maximum 90 words. Return plain text, with no HTML or Markdown.",
            "Output two concise paragraphs: a brief explanation of what happened, when, and who is affected; then a line beginning 'Why it matters:' with the practical security impact.",
        )),
        temperature=0.2,
        max_output_tokens=400,
    )

    try:
        response = await client.models.generate_content(model=primary_model, contents=contents, config=config)
    except genai_errors.APIError as exc:
        if not should_try_fallback(exc.code) or fallback_model == primary_model:
            raise
        log.warning("Gemini model %s returned API error %s; retrying with %s", primary_model, exc.code, fallback_model)
    else:
        if response.text:
            return response.text
        if fallback_model == primary_model:
            raise RuntimeError(f"Gemini model {primary_model} returned an empty response")
        log.warning("Gemini model %s returned an empty response; retrying with %s", primary_model, fallback_model)

    fallback_response = await client.models.generate_content(model=fallback_model, contents=contents, config=config)
    if not fallback_response.text:
        raise RuntimeError(f"Gemini fallback model {fallback_model} returned an empty response")
    return fallback_response.text


async def deliver(chat_id: int, context: ContextTypes.DEFAULT_TYPE, manual: bool = False) -> int:
    client = context.application.bot_data["gemini"]
    prefs = get_chat(chat_id)
    all_stories = await fetch_stories()
    sent_by_chat = state["sent"]
    chat_key = str(chat_id)
    sent_ids = sent_by_chat.get(chat_key, [])
    seen = set(sent_ids)
    minimum = int(os.getenv("MIN_RELEVANCE_SCORE", "3"))
    limit = int(os.getenv("MAX_STORIES_PER_BRIEFING", "4"))
    candidates_by_uid: dict[str, Story] = {}
    for story in all_stories:
        story.score = relevance(story, prefs.get("topics", []))
        try:
            published = parsedate_to_datetime(story.published)
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - published.astimezone(timezone.utc)).total_seconds() > 72 * 3600:
                continue
        except (TypeError, ValueError, OverflowError):
            # If a publisher omits a parseable date, relevance and deduplication still apply.
            pass
        if story.uid not in seen and story.score >= minimum:
            current = candidates_by_uid.get(story.uid)
            if current is None or story.score > current.score:
                candidates_by_uid[story.uid] = story
    candidates = list(candidates_by_uid.values())
    candidates.sort(key=lambda s: (s.score, s.published), reverse=True)
    candidates = candidates[:limit]
    if not candidates:
        if manual:
            await context.bot.send_message(chat_id, "Não encontrei notícias recentes com pontuação alta para os seus temas. Vou continuar filtrando para evitar excesso de mensagens.")
        return 0
    delivered_count = 0
    for story in candidates:
        if story.uid in seen:
            continue
        try:
            body = await write_briefing(client, story, prefs.get("language", "Português"))
            body = clean_text(body)
            language = prefs.get("language", "Português")
            message = format_story_message(story.title, body, story.source, story.link, language)
            await context.bot.send_message(chat_id, message, disable_web_page_preview=True)
        except Exception:
            log.exception("Could not brief %s", story.link)
            fallback_note = (
                "Não consegui gerar o resumo agora. Você pode abrir a matéria pelo link abaixo."
                if prefs.get("language", "Português").lower().startswith("port")
                else "I couldn't generate the summary right now. You can read the article at the link below."
            )
            try:
                message = format_story_message(story.title, fallback_note, story.source, story.link, prefs.get("language", "Português"))
                await context.bot.send_message(chat_id, message, disable_web_page_preview=True)
                delivered_count += 1
            except Exception:
                log.exception("Could not send fallback article link for %s", story.link)
            continue

        seen.add(story.uid)
        sent_ids.append(story.uid)
        sent_by_chat[chat_key] = sent_ids[-500:]
        delivered_count += 1
        try:
            save_state()
        except OSError:
            log.exception("Brief sent, but state could not be saved for chat %s", chat_id)
    return delivered_count


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    get_chat(chat_id)
    await update.message.reply_text(
        "Olá! Eu sou o James. Vou procurar notícias de cibersegurança e enviar até quatro histórias relevantes por envio, em português.\n\n"
        "Seus temas iniciais: ameaças e vazamentos.\n"
        "Comandos:\n"
        "• /topics threats,breaches,ransomware,policy,research\n"
        "• /language Português ou English\n"
        "• /now ou /update para buscar agora\n"
        "• /settings"
    )


async def topics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    prefs = get_chat(chat_id)
    allowed = set(TOPICS)
    raw = " ".join(context.args).lower().replace(" ", "")
    if not raw:
        await update.message.reply_text("Temas disponíveis: threats, breaches, ransomware, policy, research. Exemplo: /topics threats,breaches")
        return
    chosen = list(dict.fromkeys(t for t in raw.split(",") if t in allowed))
    if not chosen:
        await update.message.reply_text("Não reconheci esses temas. Use: threats, breaches, ransomware, policy, research.")
        return
    prefs["topics"] = chosen
    save_state()
    await update.message.reply_text("Temas atualizados: " + ", ".join(chosen))


async def language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    prefs = get_chat(update.effective_chat.id)
    value = " ".join(context.args).strip()
    if not value:
        await update.message.reply_text("Use /language Português ou /language English")
        return
    prefs["language"] = value[:40]
    save_state()
    await update.message.reply_text(f"Idioma das próximas briefings: {prefs['language']}")


async def settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    prefs = get_chat(update.effective_chat.id)
    hours = os.getenv("DAILY_BRIEFING_HOURS", os.getenv("DAILY_BRIEFING_HOUR", "8"))
    await update.message.reply_text(
        f"Temas: {', '.join(prefs['topics'])}\nIdioma: {prefs['language']}\n"
        f"Horários automáticos: {hours} ({os.getenv('TIMEZONE', 'America/Fortaleza')})\n"
        f"Até {os.getenv('MAX_STORIES_PER_BRIEFING', '4')} notícias por envio"
    )


async def now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Vou procurar as notícias relevantes mais recentes…")
    await deliver(update.effective_chat.id, context, manual=True)


async def authorize_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    allowed_ids = context.application.bot_data["allowed_user_ids"]
    if not is_authorized(user.id if user else None, chat.type if chat else None, allowed_ids):
        # Stop before command handlers; unauthorized users receive no response.
        raise ApplicationHandlerStop


async def daily_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    for chat_id in list(state.get("chats", {})):
        await deliver(int(chat_id), context)


async def post_init(application: Application) -> None:
    tz = ZoneInfo(os.getenv("TIMEZONE", "America/Fortaleza"))
    hours_value = os.getenv("DAILY_BRIEFING_HOURS", os.getenv("DAILY_BRIEFING_HOUR", "8"))
    try:
        hours = parse_briefing_hours(hours_value)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    application.bot_data["gemini"] = genai.Client(api_key=os.environ["GEMINI_API_KEY"]).aio
    for hour in hours:
        delivery_time = datetime.now(tz).replace(hour=hour, minute=0, second=0, microsecond=0).timetz()
        application.job_queue.run_daily(daily_job, time=delivery_time, name=f"daily-briefing-{hour}")


async def post_shutdown(application: Application) -> None:
    await application.bot_data["gemini"].aclose()


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token or not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and GEMINI_API_KEY (see .env.example).")
    try:
        allowed_user_ids = parse_allowed_user_ids(os.getenv("TELEGRAM_ALLOWED_USER_IDS"))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    load_state()
    app = Application.builder().token(token).post_init(post_init).post_shutdown(post_shutdown).build()
    app.bot_data["allowed_user_ids"] = allowed_user_ids
    app.add_handler(TypeHandler(Update, authorize_update), group=-1)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("topics", topics))
    app.add_handler(CommandHandler("language", language))
    app.add_handler(CommandHandler("settings", settings))
    app.add_handler(CommandHandler(["now", "update"], now))
    app.run_polling()


if __name__ == "__main__":
    main()
