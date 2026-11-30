# James — Telegram cybersecurity briefings

James watches a small set of public cybersecurity news feeds, scores stories against each subscriber's chosen topics, and sends a short Portuguese or English briefing explaining what happened, who or what is affected, and why it matters. Each story includes a link to its source. James sends up to four matching stories per delivery at each configured hour and ignores stories older than 72 hours when a feed supplies a usable publication date.

## Set up

1. Create a Telegram bot by messaging [@BotFather](https://t.me/BotFather) and copy its token.
2. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/) for the article briefings. Check Google's current free-tier quotas and data-use terms before deploying.
3. Install Python 3.10 or newer, then run:

   ```sh
   python -m venv .venv
   . .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   ```

4. Put your Telegram token and Gemini key in `.env`. James uses `gemini-3.1-flash-lite` by default and falls back to `gemini-3.5-flash` for temporary API errors; set `GEMINI_MODEL` or `GEMINI_FALLBACK_MODEL` to choose other available models. Set `TIMEZONE` and `DAILY_BRIEFING_HOURS` to choose the local delivery timezone and hours; for example, `8,14,20` schedules briefings at 8 AM, 2 PM, and 8 PM.
5. Start James with `python bot.py`, then open your bot in Telegram and send `/start`.

James is private by default: add your numeric Telegram user ID to `TELEGRAM_ALLOWED_USER_IDS` in `gemini.env` (or `.env`). Find your ID using a trusted Telegram ID bot, then configure it before starting James. Separate multiple IDs with commas. James silently ignores everyone else and ignores all group chats. If the allowlist is missing or invalid, James refuses to start.

Use `/now` or `/update` in your private chat with James to request a briefing immediately at any time. Both commands use the same recent-story filters and avoid sending stories already delivered to you.

Keep `.env` and `gemini.env` private. `data/james_state.json` stores chat IDs, preferences, and deduplication data on the machine running the bot. Back it up if needed; do not publish it.

## Security checks

Install the development checks and run them locally:

```sh
pip install -r requirements-dev.txt
bash scripts/security-checks.sh
```

These checks scan unignored repository files for common provider and cloud credentials, run Bandit and CodeQL static analysis, audit runtime and development dependencies with `pip-audit`, and verify GitHub Actions use immutable commit pins. Dependabot checks Python and GitHub Actions dependencies weekly. If an `infra/` directory is added, Trivy scans its IaC files for configuration issues; install it locally with `bash scripts/install-trivy.sh` before running the checks. See [SECURITY.md](SECURITY.md) for coverage and the cloud-readiness boundary.

## Telegram commands

- `/start` — register the chat and show the defaults.
- `/topics threats,breaches,ransomware,policy,research` — choose topics. Available topics are `threats`, `breaches`, `ransomware`, `policy`, and `research`.
- `/language Português` or `/language English` — set briefing language.
- `/settings` — show your current preferences.
- `/now` or `/update` — request a briefing immediately.

James starts with **threats and breaches**, sends a digest (up to four stories) at each configured daily hour, and writes in Portuguese. The source list and scoring rules are at the top of `bot.py` and can be adjusted as you learn what you want to follow.

## Notes

The bot uses public RSS feeds; publishers may change or remove feed URLs. Story selection uses transparent keyword matching, so it may miss stories that use unexpected wording. The language model writes the brief from the headline, date, publisher, and feed excerpt; it does not fetch or independently verify the full article. It leaves unspecified details out rather than guessing. The article link is included so you can read the original reporting.
