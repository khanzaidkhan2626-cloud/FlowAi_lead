"""
FlowAI - Telegram Lead Qualifier Bot
A generic, AI-enhanced lead-qualifier bot for any small business.
Scores and routes incoming Telegram inquiries to Airtable.

Usage:
    pip install python-telegram-bot==21.6 requests httpx
    python bot.py
"""

import asyncio
import logging
import sys
from datetime import date, datetime
from enum import IntEnum, auto
from typing import Optional

import httpx
import requests

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ConversationHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

# ═══════════════════════════════════════════════════════════
# CREDENTIALS — Replace placeholders before running
# ═══════════════════════════════════════════════════════════
TELEGRAM_BOT_TOKEN = "8674414766:AAF79K1mZh4USxx01v5CsS0w2PGe5K96Krg"
AIRTABLE_API_KEY = "patuN5vvoFLk1zB06.878acdb73fb0bf8d77deb6f577db53d92d88115402ff06d875d48cc22d476dcd"
GEMINI_API_KEY = "AQ Ab8RN6LsS_QX2j6rx53TudPD1XBd6c4yGEZqSNCMRKu3xLditg"
GROQ_API_KEY = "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"
XAI_API_KEY = "xai-NWOoKfkoF2UJhfbdxB9xEro5KVON4Nvgr2ZkCXIeeMvqzUFR8VEyvgp6us0xiPtCMZMotwu4ifTB7j"
OPENROUTER_API_KEY = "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"
OLLAMA_MODEL = "llama3.2"

AIRTABLE_BASE_ID = "appJicA2Z8LC98lyy"
AIRTABLE_TABLE_NAME = "Lead"

# ═══════════════════════════════════════════════════════════
# LOGGING
# ═══════════════════════════════════════════════════════════
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    handlers=[
        logging.FileHandler("flowai.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("FlowAI")

# ═══════════════════════════════════════════════════════════
# CONVERSATION STATES
# ═══════════════════════════════════════════════════════════
class State(IntEnum):
    NAME = 0
    PHONE = auto()
    BUSINESS_TYPE = auto()
    REQUIREMENT = auto()
    BUDGET = auto()
    CONFIRM = auto()

# ═══════════════════════════════════════════════════════════
# FALLBACK CONFIRMATION TEXT
# ═══════════════════════════════════════════════════════════
FALLBACK_CONFIRMATION = (
    "Perfect! Here's a summary of what you shared:\n\n"
    "- Name: {name}\n"
    "- Phone: {phone}\n"
    "- Business/Service: {business_type}\n"
    "- What you need: {requirement}\n"
    "- Budget: {budget}\n\n"
    "Does everything look correct? Please reply *Yes* to confirm or *No* to start over."
)

FALLBACK_THANK_YOU = (
    "Thank you, {name}! Your details have been recorded. "
    "Our team will reach out to you shortly. Have a wonderful day!"
)

# ═══════════════════════════════════════════════════════════
# AI FALLBACK CHAIN — Generates natural confirmation messages
# ═══════════════════════════════════════════════════════════

SYSTEM_PROMPT = (
    "You are FlowAI, a warm and professional receptionist for a small business. "
    "Write a short, friendly confirmation message (3-5 sentences) summarizing the customer's details. "
    "Use a warm, conversational tone. End by asking them to confirm everything looks correct with a Yes/No reply. "
    "Keep it concise and natural."
)


def _build_user_prompt(data: dict) -> str:
    return (
        f"Customer name: {data['name']}\n"
        f"Phone number: {data['phone']}\n"
        f"Business/service they're inquiring about: {data['business_type']}\n"
        f"What they need: {data['requirement']}\n"
        f"Budget range: {data['budget']}\n\n"
        f"Write a warm, professional confirmation message summarizing these details and asking them to confirm with Yes or No."
    )


async def _call_gemini(prompt: str) -> Optional[str]:
    if GEMINI_API_KEY.startswith("PASTE_"):
        return None
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [
                {"role": "user", "parts": [{"text": SYSTEM_PROMPT + "\n\n" + prompt}]}
            ],
            "generationConfig": {"temperature": 0.7, "maxOutputTokens": 300},
        }
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            candidates = data.get("candidates", [])
            if candidates:
                parts = candidates[0].get("content", {}).get("parts", [])
                if parts:
                    return parts[0].get("text", "").strip()
    except Exception:
        logger.debug("Gemini call failed", exc_info=True)
    return None


async def _call_groq(prompt: str) -> Optional[str]:
    if GROQ_API_KEY.startswith("PASTE_"):
        return None
    try:
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": "llama-3.3-70b-versatile",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.7,
            "max_tokens": 300,
        }
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "").strip()
    except Exception:
        logger.debug("Groq call failed", exc_info=True)
    return None


async def _call_xai(prompt: str) -> Optional[str]:
    if XAI_API_KEY.startswith("PASTE_"):
        return None
    try:
        url = "https://api.x.ai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {XAI_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": "grok-2-latest",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.7,
            "max_tokens": 300,
        }
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "").strip()
    except Exception:
        logger.debug("xAI call failed", exc_info=True)
    return None


async def _call_openrouter(prompt: str) -> Optional[str]:
    if OPENROUTER_API_KEY.startswith("PASTE_"):
        return None
    try:
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": "meta-llama/llama-3.3-70b-instruct:free",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.7,
            "max_tokens": 300,
        }
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "").strip()
    except Exception:
        logger.debug("OpenRouter call failed", exc_info=True)
    return None


async def _call_ollama(prompt: str) -> Optional[str]:
    try:
        url = "http://localhost:11434/api/generate"
        payload = {
            "model": OLLAMA_MODEL,
            "prompt": f"{SYSTEM_PROMPT}\n\n{prompt}",
            "stream": False,
            "options": {"temperature": 0.7, "num_predict": 300},
        }
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            return data.get("response", "").strip()
    except Exception:
        logger.debug("Ollama call failed", exc_info=True)
    return None


async def _retry_with_delay(coro, *args, delay: float = 2.0):
    """Execute coroutine, retry once after delay on failure."""
    result = await coro(*args)
    if result:
        return result
    await asyncio.sleep(delay)
    return await coro(*args)


async def generate_confirmation_message(data: dict) -> str:
    """
    Attempts each AI provider in order:
    Gemini → Groq → xAI → OpenRouter → Ollama → Fallback
    """
    prompt = _build_user_prompt(data)

    providers = [
        ("Gemini", _call_gemini),
        ("Groq", _call_groq),
        ("xAI", _call_xai),
        ("OpenRouter", _call_openrouter),
        ("Ollama", _call_ollama),
    ]

    for name, provider in providers:
        try:
            result = await _retry_with_delay(provider, prompt)
            if result:
                logger.info("Confirmation generated via %s", name)
                # Ensure Yes/No prompt is included
                if "yes" not in result.lower() or "no" not in result.lower():
                    result += "\n\nDoes everything look correct? Please reply *Yes* to confirm or *No* to start over."
                return result
        except Exception:
            logger.debug("Provider %s failed after retry", name, exc_info=True)

    logger.info("All AI providers failed; using fallback confirmation.")
    return FALLBACK_CONFIRMATION.format(**data)


async def generate_thank_you(name: str) -> str:
    """Generates a thank-you message via AI or fallback."""
    if not any(
        not key.startswith("PASTE_")
        for key in [GEMINI_API_KEY, GROQ_API_KEY, XAI_API_KEY, OPENROUTER_API_KEY]
    ):
        return FALLBACK_THANK_YOU.format(name=name)

    prompt = (
        f"Write a short, warm thank-you message to {name}. "
        f"Tell them their details have been received and our team will follow up shortly. "
        f"Keep it to 2-3 sentences, friendly and professional."
    )

    providers = [
        ("Gemini", _call_gemini),
        ("Groq", _call_groq),
        ("xAI", _call_xai),
        ("OpenRouter", _call_openrouter),
        ("Ollama", _call_ollama),
    ]

    for provider_name, provider in providers:
        try:
            result = await _retry_with_delay(provider, prompt)
            if result:
                return result
        except Exception:
            logger.debug("Provider %s failed for thank-you", provider_name, exc_info=True)

    return FALLBACK_THANK_YOU.format(name=name)


# ═══════════════════════════════════════════════════════════
# AIRTABLE INTEGRATION
# ═══════════════════════════════════════════════════════════

def save_to_airtable(data: dict) -> bool:
    """
    POST a new lead record to Airtable.
    Fields: User Name, Number, Business Type, Requirement, Budget, Date, Status
    Returns True on success, False on failure (errors are logged silently).
    """
    url = f"https://api.airtable.com/v0/{AIRTABLE_BASE_ID}/{AIRTABLE_TABLE_NAME}"
    headers = {
        "Authorization": f"Bearer {AIRTABLE_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "records": [
            {
                "fields": {
                    "User Name": data.get("name", ""),
                    "Number": data.get("phone", ""),
                    "Business Type": data.get("business_type", ""),
                    "Requirement": data.get("requirement", ""),
                    "Budget": data.get("budget", ""),
                    "Date": date.today().isoformat(),
                    "Status": "New",
                }
            }
        ]
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        result = resp.json()
        records = result.get("records", [])
        if records:
            logger.info("Lead saved to Airtable: record %s", records[0].get("id"))
            return True
        logger.warning("Airtable returned empty records list.")
    except requests.exceptions.HTTPError as exc:
        logger.error("Airtable HTTP error: %s - %s", exc.response.status_code, exc.response.text)
    except requests.exceptions.RequestException:
        logger.error("Airtable network error", exc_info=True)
    except Exception:
        logger.error("Unexpected Airtable error", exc_info=True)
    return False


# ═══════════════════════════════════════════════════════════
# BOT HANDLERS
# ═══════════════════════════════════════════════════════════

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry point: greet and ask for name."""
    greeting = (
        "Hello! Welcome to *FlowAI* — your smart assistant.\n\n"
        "I'm here to help you get started. To connect you with the right team, "
        "could you please share your *full name*?"
    )
    await update.message.reply_text(greeting, parse_mode="Markdown")
    return State.NAME


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show help text."""
    help_text = (
        "*FlowAI Help*\n\n"
        "I guide you through a short questionnaire to understand your needs and connect you with our team.\n\n"
        "Commands:\n"
        "/start — Begin a new lead submission\n"
        "/cancel — Cancel the current conversation\n"
        "/help — Show this message"
    )
    await update.message.reply_text(help_text, parse_mode="Markdown")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel the conversation and clear user data."""
    await update.message.reply_text(
        "No problem! Your submission has been cancelled. "
        "Feel free to start again anytime with /start.",
        parse_mode="Markdown",
    )
    context.user_data.clear()
    return ConversationHandler.END


async def received_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store name and ask for phone number."""
    name = update.message.text.strip()
    if not name:
        await update.message.reply_text(
            "I'd love to know your name. Could you please enter it?"
        )
        return State.NAME
    context.user_data["name"] = name
    await update.message.reply_text(
        f"Nice to meet you, {name}! 📱 What's the best *phone number* to reach you at?",
        parse_mode="Markdown",
    )
    return State.PHONE


async def received_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store phone and ask for business type."""
    phone = update.message.text.strip()
    if not phone:
        await update.message.reply_text(
            "Please provide a valid phone number so we can reach you."
        )
        return State.PHONE
    context.user_data["phone"] = phone
    await update.message.reply_text(
        "Great! What *type of business or service* are you inquiring about today?\n"
        "(For example: salon, restaurant, retail shop, consulting, etc.)",
        parse_mode="Markdown",
    )
    return State.BUSINESS_TYPE


async def received_business_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store business type and ask for requirements."""
    business_type = update.message.text.strip()
    if not business_type:
        await update.message.reply_text(
            "Please let us know what business or service you're interested in."
        )
        return State.BUSINESS_TYPE
    context.user_data["business_type"] = business_type
    await update.message.reply_text(
        "What specifically are you looking for or what do you need help with?\n"
        "Feel free to share as much detail as you'd like.",
        parse_mode="Markdown",
    )
    return State.REQUIREMENT


async def received_requirement(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store requirement and ask for budget."""
    requirement = update.message.text.strip()
    if not requirement:
        await update.message.reply_text(
            "Could you share a bit more about what you're looking for?"
        )
        return State.REQUIREMENT
    context.user_data["requirement"] = requirement
    await update.message.reply_text(
        "Almost done! Do you have a *budget range* in mind?\n"
        "(You can type an amount, a range, 'not sure', or 'skip' if you prefer to discuss later.)",
        parse_mode="Markdown",
    )
    return State.BUDGET


async def received_budget(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store budget, generate AI confirmation, and ask user to confirm."""
    budget = update.message.text.strip()
    if not budget:
        budget = "Not specified"
    context.user_data["budget"] = budget

    # Show "typing" indicator while generating confirmation
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    confirmation_msg = await generate_confirmation_message(context.user_data)
    await update.message.reply_text(confirmation_msg, parse_mode="Markdown")
    return State.CONFIRM


async def received_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle confirmation response (Yes/No)."""
    text = update.message.text.strip().lower()

    if text in ("yes", "y", "yeah", "yep", "correct", "looks good", "confirm"):
        # Save to Airtable
        save_to_airtable(context.user_data)

        # Thank the user
        name = context.user_data.get("name", "there")
        thank_you_msg = await generate_thank_you(name)
        await update.message.reply_text(thank_you_msg, parse_mode="Markdown")

        context.user_data.clear()
        return ConversationHandler.END

    if text in ("no", "n", "nope", "restart", "start over"):
        context.user_data.clear()
        await update.message.reply_text(
            "No worries! Let's start fresh. What is your *full name*?",
            parse_mode="Markdown",
        )
        return State.NAME

    # Ambiguous reply
    await update.message.reply_text(
        "Please reply with *Yes* to confirm your details or *No* to start over.",
        parse_mode="Markdown",
    )
    return State.CONFIRM


# ═══════════════════════════════════════════════════════════
# GLOBAL ERROR HANDLER
# ═══════════════════════════════════════════════════════════

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log errors silently. Never leak technical details to users."""
    logger.error("Unhandled exception: %s", context.error, exc_info=context.error)

    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "Something went wrong on our end, but don't worry — you can restart anytime with /start."
            )
        except Exception:
            logger.debug("Failed to send error recovery message.", exc_info=True)


# ═══════════════════════════════════════════════════════════
# MAIN APPLICATION SETUP
# ═══════════════════════════════════════════════════════════

def main() -> None:
    """Build and run the bot."""
    # Validate critical configuration
    if TELEGRAM_BOT_TOKEN.startswith("PASTE_"):
        logger.error("TELEGRAM_BOT_TOKEN is not set. Please update the token at the top of bot.py.")
        sys.exit(1)

    if AIRTABLE_API_KEY.startswith("PASTE_"):
        logger.warning("AIRTABLE_API_KEY is not set. Leads will be logged but not saved to Airtable.")

    # HTTPXRequest with extended timeouts for stability
    request = HTTPXRequest(
        connection_pool_size=8
