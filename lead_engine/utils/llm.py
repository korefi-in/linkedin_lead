import re
import time
import logging
import anthropic
from config import ANTHROPIC_API_KEY, SCORING_MODEL

logger = logging.getLogger(__name__)


class LLMException(Exception):
    pass


class LLMParseException(Exception):
    pass


def extract_json(raw: str) -> str:
    """Extract JSON from LLM output that may contain reasoning text or markdown fences."""
    # Try a ```json ... ``` block anywhere in the response
    match = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    if match:
        return match.group(1).strip()
    # Fall back to the raw string (already clean JSON or will fail parsing)
    return raw.strip()


_client = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    return _client


def call_llm(
    prompt: str,
    system_prompt: str = "",
    model: str = SCORING_MODEL,
    max_tokens: int = 4096,
    temperature: float = 0.0,
) -> str:
    client = _get_client()
    messages = [{"role": "user", "content": prompt}]

    for attempt in range(3):
        try:
            kwargs = {
                "model": model,
                "max_tokens": max_tokens,
                "messages": messages,
                "temperature": temperature,
            }
            if system_prompt:
                kwargs["system"] = system_prompt

            response = client.messages.create(**kwargs)
            logger.debug(
                "LLM call: model=%s  in=%d tokens  out=%d tokens",
                model, response.usage.input_tokens, response.usage.output_tokens,
            )
            return response.content[0].text

        except anthropic.RateLimitError as e:
            wait = (attempt + 1) * 65  # 65s, 130s, 195s — outlasts the 60s token window
            logger.warning("Rate limit hit (attempt %d/3). Waiting %ds. %s", attempt + 1, wait, e)
            if attempt < 2:
                time.sleep(wait)
            else:
                raise LLMException(f"Rate limit exceeded after 3 attempts: {e}")

        except anthropic.APIStatusError as e:
            # 529 OverloadedError and other transient server-side issues — back off and retry
            if getattr(e, "status_code", None) == 529 or "overloaded" in str(e).lower():
                wait = (attempt + 1) * 30  # 30s, 60s, 90s
                logger.warning(
                    "Anthropic API overloaded (attempt %d/3). Waiting %ds. %s",
                    attempt + 1, wait, e,
                )
                if attempt < 2:
                    time.sleep(wait)
                    continue
                raise LLMException(f"Anthropic API overloaded after 3 attempts: {e}")
            raise LLMException(f"Anthropic API error: {e}")

        except anthropic.APIError as e:
            raise LLMException(f"Anthropic API error: {e}")


def call_llm_with_web_search(
    prompt: str,
    system_prompt: str = "",
    model: str = SCORING_MODEL,
    max_tokens: int = 16000,
    temperature: float = 0.0,
) -> str:
    """
    Call Claude with the built-in web search tool enabled.
    Claude will autonomously search the web as needed and return a final text response.
    Uses the beta messages endpoint.
    """
    client = _get_client()
    messages = [{"role": "user", "content": prompt}]

    for attempt in range(3):
        try:
            kwargs = {
                "model": model,
                "max_tokens": max_tokens,
                "messages": messages,
                "temperature": temperature,
                "tools": [{"type": "web_search_20250305", "name": "web_search"}],
                "betas": ["web-search-2025-03-05"],
            }
            if system_prompt:
                kwargs["system"] = system_prompt

            response = client.beta.messages.create(**kwargs)

            # Response content may contain web_search_tool_use, web_search_tool_result,
            # and text blocks. Extract the final text block.
            logger.debug(
                "LLM web-search call: model=%s  in=%d tokens  out=%d tokens",
                model, response.usage.input_tokens, response.usage.output_tokens,
            )
            for block in reversed(response.content):
                if hasattr(block, "type") and block.type == "text":
                    return block.text

            raise LLMException("Web search response contained no text block.")

        except anthropic.RateLimitError as e:
            wait = (attempt + 1) * 65  # 65s, 130s, 195s — outlasts the 60s token window
            logger.warning(
                "Rate limit hit on web search call (attempt %d/3). Waiting %ds. %s",
                attempt + 1, wait, e,
            )
            if attempt < 2:
                time.sleep(wait)
            else:
                raise LLMException(f"Rate limit exceeded after 3 attempts: {e}")

        except anthropic.APIStatusError as e:
            if getattr(e, "status_code", None) == 529 or "overloaded" in str(e).lower():
                wait = (attempt + 1) * 30
                logger.warning(
                    "Anthropic API overloaded on web search (attempt %d/3). Waiting %ds. %s",
                    attempt + 1, wait, e,
                )
                if attempt < 2:
                    time.sleep(wait)
                    continue
                raise LLMException(f"Anthropic API overloaded after 3 attempts: {e}")
            raise LLMException(f"Anthropic API error (web search): {e}")

        except anthropic.APIError as e:
            raise LLMException(f"Anthropic API error (web search): {e}")
