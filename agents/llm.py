"""Gemini access through LangChain, with a call counter and friendly error handling."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request

import config


class LLMUnavailable(Exception):
    """Missing key/model, quota exhausted, or a model error. The message is safe to show to users."""


class LLMClient:
    """Thin wrapper around any LangChain chat model (anything with `.invoke(prompt)`)."""

    def __init__(self, chat_model, retries: int = 2, backoff: float = 4.0) -> None:
        self.chat_model = chat_model
        self.retries = retries
        self.backoff = backoff
        self.calls = 0

    def ask(self, prompt: str) -> str:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                self.calls += 1
                reply = self.chat_model.invoke(prompt)
                content = getattr(reply, "content", reply)
                if isinstance(content, list):                      # some models return content blocks
                    content = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
                return str(content)
            except Exception as exc:                               # noqa: BLE001 - classify below
                last = exc
                text = str(exc).lower()
                if "404" in text or "not found" in text:
                    raise LLMUnavailable("The configured Gemini model was not found. Change GEMINI_MODEL in .env "
                                         "to a model available to your key.") from exc
                if "api key" in text or "permission" in text or "401" in text or "403" in text:
                    raise LLMUnavailable("Gemini rejected the API key. Check GOOGLE_API_KEY in .env.") from exc
                if "429" in text or "quota" in text or "resource_exhausted" in text or "rate" in text:
                    if attempt < self.retries:
                        time.sleep(self.backoff * (attempt + 1))
                        continue
                    raise LLMUnavailable("Gemini quota / rate limit reached. Wait a minute, or try a smaller "
                                         "project or another model.") from exc
                if attempt < self.retries:
                    time.sleep(1)
                    continue
        raise LLMUnavailable(f"Gemini request failed: {str(last)[:200]}")


def build_llm() -> LLMClient:
    """Create the Gemini client from .env settings, raising LLMUnavailable with a helpful message."""
    key, model = config.get_api_key(), config.get_model_name()
    if not key:
        raise LLMUnavailable("GOOGLE_API_KEY is missing. Copy .env.example to .env and add your Gemini API key.")
    if not model:
        raise LLMUnavailable("GEMINI_MODEL is missing. Set it in .env to a model available to your key.")
    from langchain_google_genai import ChatGoogleGenerativeAI
    return LLMClient(ChatGoogleGenerativeAI(model=model, google_api_key=key, temperature=0))


def list_available_models(timeout: int = 10) -> list[str]:
    """Ask the Gemini API which models support generateContent for this key (helps pick GEMINI_MODEL)."""
    key = config.get_api_key()
    if not key:
        raise LLMUnavailable("GOOGLE_API_KEY is missing.")
    url = "https://generativelanguage.googleapis.com/v1beta/models?" + urllib.parse.urlencode({"key": key})
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.load(resp)
    except Exception as exc:                                       # noqa: BLE001
        raise LLMUnavailable(f"Could not list models: {type(exc).__name__}") from exc
    return sorted(m["name"].removeprefix("models/") for m in data.get("models", [])
                  if "generateContent" in m.get("supportedGenerationMethods", []))


# response parsing helpers
def extract_json(text: str):
    """Parse a JSON value from an LLM reply (tolerates ```json fences and surrounding prose)."""
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    for opener, closer in (("[", "]"), ("{", "}")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start:end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError("no valid JSON found in the model reply")


def extract_code_block(text: str) -> str:
    match = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.S)
    return (match.group(1) if match else text).strip("\n") + "\n"


def extract_tag(text: str, tag: str) -> str:
    match = re.search(rf"<{tag}>\n?(.*?)\n?</{tag}>", text, re.S)
    return match.group(1) if match else ""


def render_prompt(name: str, **values: str) -> str:
    """Load prompts/<name>.txt and fill `<<key>>` placeholders (plain replace, so code braces are safe)."""
    text = (config.BASE_DIR / "prompts" / f"{name}.txt").read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace(f"<<{key}>>", str(value))
    return text
