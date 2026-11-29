"""James: a low-noise cybersecurity news briefing bot for Telegram."""

from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import html
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from google import genai
from google.genai import errors as genai_errors
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, ApplicationHandlerStop, CommandHandler, ContextTypes, TypeHandler
from access_control import is_authorized, parse_allowed_user_ids
from schedule_config import parse_briefing_hours
from state_data import normalize_state
from telegram_messages import format_story_message
from model_fallback import should_try_fallback
from state_paths import get_state_path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("james")
PROJECT_DIR = Path(__file__).resolve().parent
ENV_FILE = PROJECT_DIR / "gemini.env"
if not ENV_FILE.is_file():
    ENV_FILE = PROJECT_DIR / ".env"
load_dotenv(ENV_FILE)

FEEDS = [
    ("CISA", "https://www.cisa.gov/news.xml"),
    ("BleepingComputer", "https://www.bleepingcomputer.com/feed/"),
    ("Krebs on Security", "https://krebsonsecurity.com/feed/"),
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews"),
    ("SecurityWeek", "https://www.securityweek.com/feed/"),
    ("CyberScoop", "https://cyberscoop.com/"),
    ("The Record", "https://therecord.media/"),
    ("Help Net Security", "https://www.helpnetsecurity.com/"),
    ("Security Leaders", "https://securityleaders.com.br/"),
]
TOPICS = {
    "breaches": ["breach", "data leak", "leaked", "exposed", "compromis", "stolen data", "vazamento", "violação"],
    "ransomware": ["ransomware", "extortion", "ransom", "seized", "cryptolocker"],
    "threats": ["zero-day", "zero day", "actively exploited", "apt", "cyberattack", "campaign", "vulnerability", "exploit", "cve-"],
    "policy": ["cisa", "government", "sanction", "law", "regulation", "fine", "legislation"],
    "research": ["research", "discovered", "proof-of-concept", "security flaw", "researchers"],
}
DEFAULT_PREFERENCES = {"topics": ["threats", "breaches"], "language": "Português", "frequency": "daily"}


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
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def get_chat(chat_id: int) -> dict:
    key = str(chat_id)
    if key not in state["chats"]:
        state["chats"][key] = dict(DEFAULT_PREFERENCES)
        save_state()
    return state["chats"][key]


def clean_text(value: str) -> str:
    return re.sub(r"<[^>]+>", " ", html.unescape(value or "")).strip()


def parse_feed(source: str, url: str) -> list[Story]:
    request = urllib.request.Request(url, headers={"User-Agent": "JamesCyberBriefing/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            root = ET.fromstring(response.read())
    except (OSError, ET.ParseError, urllib.error.URLError) as exc:
        log.warning("Feed %s unavailable: %s", source, exc)
        return []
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
        system_instruction=(
        "You are James, a cybersecurity news editor."
	"Read the supplied article and explain the news to someone who has basic computer knowledge but is not a cybersecurity professional."
	"Write a short briefing that answers:"
	"- What happened?"
	"- Who or what is affected?"
	"- Why does it matter?"
	"RULES:"
	"- Use only information provided in the source."
	"- Never invent facts or make unsupported assumptions."
	"- Explain technical terms in simple language."
	"- Focus on the most important information."
	"- Avoid unnecessary details, repetition and sensationalism."
	"- If something is unknown, simply leave it out rather than guessing."
	"- Write in {{language}}."
	"- Maximum 120 words."
	"OUTPUT:"
	"**[Short and informative headline]**"
	"[Brief explanation of what happened and who is affected.]"
	"**Why it matters:** [Practical security impact.]"
	"**Source:** {{source_url}}"
	),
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
    sent_by_chat = state.setdefault("sent", {})
    seen = set(sent_by_chat.get(str(chat_id), []))
    minimum = int(os.getenv("MIN_RELEVANCE_SCORE", "3"))
    limit = int(os.getenv("MAX_STORIES_PER_BRIEFING", "4"))
    candidates = []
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
            candidates.append(story)
    candidates.sort(key=lambda s: (s.score, s.published), reverse=True)
    candidates = candidates[:limit]
    if not candidates:
        if manual:
            await context.bot.send_message(chat_id, "Não encontrei notícias recentes com pontuação alta para os seus temas. Vou continuar filtrando para evitar excesso de mensagens.")
        return 0
    for story in candidates:
        try:
            body = await write_briefing(client, story, prefs.get("language", "Português"))
            body = clean_text(body)
            message = format_story_message(story.title, body, story.source, story.link)
            await context.bot.send_message(chat_id, message, disable_web_page_preview=True)
            seen.add(story.uid)
            sent_by_chat[str(chat_id)] = list(seen)[-500:]
            save_state()
        except Exception:
            log.exception("Could not brief %s", story.link)
            fallback_note = (
                "Não consegui gerar o resumo agora. Você pode abrir a matéria pelo link abaixo."
                if prefs.get("language", "Português").lower().startswith("port")
                else "I couldn't generate the summary right now. You can read the article at the link below."
            )
            try:
                message = format_story_message(story.title, fallback_note, story.source, story.link)
                await context.bot.send_message(chat_id, message, disable_web_page_preview=True)
            except Exception:
                log.exception("Could not send fallback article link for %s", story.link)
    return len(candidates)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    get_chat(chat_id)
    await update.message.reply_text(
        "Olá! Eu sou o James. Vou procurar notícias de cibersegurança e enviar no máximo quatro histórias relevantes por dia, em português.\n\n"
        "Seus temas iniciais: ameaças e vazamentos.\n"
        "Comandos: \n * /topics threats,breaches,ransomware,policy,research \n * /language Português ou English \n * /now ou /update para buscar agora \n * /settings"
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
    await update.message.reply_text(f"Temas: {', '.join(prefs['topics'])}\nIdioma: {prefs['language']}\nFrequência: diária (até {os.getenv('MAX_STORIES_PER_BRIEFING', '4')} notícias)")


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
    app.add_handler(CommandHandler("now", now))
    app.add_handler(CommandHandler("update", now))
    app.run_polling()


if __name__ == "__main__":
    main()
