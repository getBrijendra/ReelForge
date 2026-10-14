"""Shared plumbing for the video-asset tools: project loading, provider calls.

A "project" is a folder holding at least:

    <project>/script.txt    the narration script for the video
    <project>/input.json    the brief the script was written from

make_script.py writes script.txt from input.json alone; the legacy
make_creatives.py plus make_images.py route adds standalone images, while
make_diagrams.py can place AI-generated images directly in its frame plan.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent
HERE = Path(__file__).resolve().parent

PROVIDERS = ("gemini", "openai")

# Text models used to write creatives.json.
DEFAULT_TEXT_MODEL = {
    "gemini": "gemini-3.5-flash",
    "openai": "gpt-4.1",
}

# Image models, by --quality. Low is the default: cheapest model, 1K output.
IMAGE_MODELS = {
    "gemini": {
        "low": ("gemini-3.1-flash-lite-image", "1K"),
        "medium": ("gemini-3.1-flash-image", "1K"),
        "high": ("gemini-3-pro-image", "2K"),
    },
    "openai": {
        "low": ("gpt-image-1", "low"),
        "medium": ("gpt-image-1", "medium"),
        "high": ("gpt-image-1", "high"),
    },
}

# Frames the script's running time can be laid out in.
ASPECTS = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "3:4": (1080, 1440),
}
OPENAI_SIZES = {  # gpt-image-1 only offers these three
    "9:16": "1024x1536",
    "3:4": "1024x1536",
    "4:5": "1024x1536",
    "16:9": "1536x1024",
    "1:1": "1024x1024",
}

# Narration speed, characters of script per second of audio. Devanagari packs
# more sound into fewer characters; 8.9 is measured from ReelForge output.
CHARS_PER_SECOND = {"hi": 8.9, "mr": 8.9, "ta": 8.0, "default": 15.0}

# Fallback script length per video_type, from sample_project/input_schema.json.
WORD_LIMITS = {"shorts": 330, "full_length": 1600}


def prepare_console() -> None:
    """Windows consoles default to a legacy codepage, which mangles Devanagari
    and CJK into escape sequences. Force UTF-8 on our own streams."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def load_env() -> None:
    load_dotenv(REPO_ROOT / ".env")


def api_key_for(provider: str, override: str | None = None) -> str:
    if override:
        return override
    names = {
        "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        # An OpenRouter key wins: "openai" calls then go through OpenRouter.
        "openai": ("OPENROUTER_API_KEY", "OPENAI_API_KEY"),
    }[provider]
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    raise SystemExit(
        f"No API key for {provider}. Set {names[0]} in {REPO_ROOT / '.env'} "
        f"or pass --api-key."
    )


def mask(key: str) -> str:
    return key[:6] + "…" + key[-4:] if len(key) > 12 else "…"


# --------------------------------------------------------------------------- #
# project folder
# --------------------------------------------------------------------------- #


@dataclass
class Project:
    folder: Path
    script: str
    brief: dict

    @property
    def language(self) -> str:
        return str(self.brief.get("language") or "en").lower()

    @property
    def episode(self) -> int | None:
        """Trailing digits of the folder name: project-day2 -> 2."""
        match = re.search(r"(\d+)\s*$", self.folder.name)
        return int(match.group(1)) if match else None

    @property
    def chars_per_second(self) -> float:
        return CHARS_PER_SECOND.get(self.language, CHARS_PER_SECOND["default"])

    def estimated_seconds(self, chars_per_second: float | None = None) -> float:
        cps = chars_per_second or self.chars_per_second
        spoken = re.sub(r"\s+", " ", self.script).strip()
        return len(spoken) / cps

    def default_aspect(self) -> str:
        return "9:16" if self.brief.get("video_type") == "shorts" else "16:9"


def load_brief(folder: str | Path) -> tuple[Path, dict]:
    """The folder and its input.json. Used on its own by make_script.py, which
    runs before script.txt exists."""
    path = Path(folder).resolve()
    if not path.is_dir():
        raise SystemExit(f"Not a folder: {path}")
    brief_file = path / "input.json"
    brief: dict = {}
    if brief_file.is_file():
        try:
            brief = json.loads(brief_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{brief_file} is not valid JSON: {exc}") from exc
    return path, brief


def load_project(folder: str | Path) -> Project:
    path, brief = load_brief(folder)
    script_file = path / "script.txt"
    if not script_file.is_file():
        raise SystemExit(f"No script.txt in {path}")
    return Project(
        folder=path,
        script=script_file.read_text(encoding="utf-8").strip(),
        brief=brief,
    )


def find_example(
    folder: Path, filename: str, override: str | None = None
) -> Path | None:
    """A worked-example file, looked up beside the project then in this repo.
    Returns None when there is none; callers that require one raise."""
    if override:
        path = Path(override).resolve()
        if not path.is_file():
            raise SystemExit(f"No such file: {path}")
        return path
    for path in example_candidates(folder, filename):
        if path.is_file():
            return path
    return None


def example_candidates(folder: Path, filename: str) -> list[Path]:
    return [
        folder.parent / "sample_project" / filename,
        HERE / "sample_project" / filename,
        REPO_ROOT / "sample_project" / filename,
    ]


def find_schema_example(project: Project, override: str | None = None) -> Path:
    """The creatives_schema.json used as the worked example in the prompt."""
    found = find_example(project.folder, "creatives_schema.json", override)
    if found is not None:
        return found
    listed = "\n  ".join(
        str(p) for p in example_candidates(project.folder, "creatives_schema.json")
    )
    raise SystemExit(f"Could not find creatives_schema.json. Looked in:\n  {listed}")


def timecode(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


# --------------------------------------------------------------------------- #
# providers
# --------------------------------------------------------------------------- #


def _gemini_client(api_key: str):
    from google import genai

    return genai.Client(api_key=api_key)


def _openai_client(api_key: str):
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - depends on install
        raise SystemExit(
            "The openai package is not installed. Run:\n"
            "  .venv\\Scripts\\python.exe -m pip install -r requirements.txt"
        ) from exc
    if is_openrouter(api_key):
        return OpenAI(api_key=api_key, base_url=OPENROUTER_BASE_URL)
    return OpenAI(api_key=api_key)


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def is_openrouter(api_key: str) -> bool:
    return api_key.startswith("sk-or-")


def _openrouter_model(model: str) -> str:
    """OpenRouter names models by vendor: gpt-4.1 -> openai/gpt-4.1."""
    return model if "/" in model else f"openai/{model}"


def _usage_numbers(usage) -> dict[str, int]:
    """Token counts from either SDK's usage object, keyed the same way."""
    if usage is None:
        return {}
    def pick(*names: str) -> int | None:
        for name in names:
            value = getattr(usage, name, None)
            if value is None and isinstance(usage, dict):
                value = usage.get(name)
            if isinstance(value, (int, float)):
                return int(value)
        return None
    found = {
        # Gemini: prompt/candidates/thoughts/total; OpenAI chat: prompt/completion;
        # OpenAI images (gpt-image-1): input/output.
        "in": pick("prompt_token_count", "prompt_tokens", "input_tokens"),
        "out": pick("candidates_token_count", "completion_tokens", "output_tokens"),
        "thoughts": pick("thoughts_token_count"),
        "cached": pick("cached_content_token_count"),
        "total": pick("total_token_count", "total_tokens"),
    }
    return {k: v for k, v in found.items() if v is not None}


def report_usage(provider: str, model: str, response, kind: str) -> dict[str, int]:
    """Print one line of token accounting for a model call, text or image.
    Always prints, so a quota surprise is visible without --verbose."""
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        usage = getattr(response, "usage", None)
    numbers = _usage_numbers(usage)
    if numbers:
        if "total" not in numbers:
            numbers["total"] = numbers.get("in", 0) + numbers.get("out", 0)
        parts = "  ".join(f"{k}={v}" for k, v in numbers.items())
    else:
        parts = "(no usage reported)"
    print(f"  tokens      {provider}:{model}  [{kind}]  {parts}", flush=True)
    return numbers


def complete_json(
    provider: str,
    model: str,
    system: str,
    user: str,
    api_key: str,
    *,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> str:
    """One text completion constrained to JSON. Returns the raw JSON string."""
    if provider == "gemini":
        from google.genai import types

        client = _gemini_client(api_key)
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        response = client.models.generate_content(
            model=model, contents=user, config=config
        )
        report_usage(provider, model, response, "text")
        text = response.text
        if not text:
            reason = getattr(response.candidates[0], "finish_reason", "unknown") if response.candidates else "no candidates"
            raise RuntimeError(f"The model returned no text (finish reason: {reason}).")
        return text

    client = _openai_client(api_key)
    routed = is_openrouter(api_key)
    kwargs: dict = {
        "model": _openrouter_model(model) if routed else model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    }
    if temperature is not None:
        kwargs["temperature"] = temperature
    if max_output_tokens is not None:
        kwargs["max_tokens" if routed else "max_completion_tokens"] = max_output_tokens
    try:
        response = client.chat.completions.create(**kwargs)
    except Exception as exc:  # some models reject a non-default temperature
        if "temperature" not in str(exc) or temperature is None:
            raise
        kwargs.pop("temperature")
        response = client.chat.completions.create(**kwargs)
    report_usage(provider, model, response, "text")
    text = response.choices[0].message.content
    if not text:
        raise RuntimeError("The model returned no text.")
    return text


def generate_image(
    provider: str,
    model: str,
    prompt: str,
    *,
    api_key: str,
    aspect: str,
    size: str,
) -> tuple[bytes, str]:
    """One image. `size` is the Gemini image_size (1K/2K) or the OpenAI quality."""
    if provider == "gemini":
        from google.genai import types

        client = _gemini_client(api_key)
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE"],
                image_config=types.ImageConfig(aspect_ratio=aspect, image_size=size),
            ),
        )
        report_usage(provider, model, response, "image")
        candidates = response.candidates or []
        for candidate in candidates:
            for part in (candidate.content.parts or []) if candidate.content else []:
                if part.inline_data and part.inline_data.data:
                    return part.inline_data.data, part.inline_data.mime_type or "image/png"
        refusal = candidates[0].finish_reason if candidates else "no candidates"
        raise RuntimeError(f"No image in the response (finish reason: {refusal}).")

    if is_openrouter(api_key):
        raise SystemExit(
            "OpenRouter has no images endpoint for gpt-image-1. Use --provider gemini "
            "for images, or set OPENAI_API_KEY (and no OPENROUTER_API_KEY)."
        )
    client = _openai_client(api_key)
    response = client.images.generate(
        model=model,
        prompt=prompt,
        size=OPENAI_SIZES.get(aspect, "1024x1536"),
        quality=size,
        n=1,
    )
    report_usage(provider, model, response, "image")
    payload = response.data[0].b64_json
    if not payload:
        raise RuntimeError("No image data in the response.")
    return base64.b64decode(payload), "image/png"


# Backing off from these does not help: nothing changes while we wait.
FATAL_SIGNS = (
    "no credits remaining",
    "insufficient_quota",
    "billing",
    "api key not valid",
    "invalid_api_key",
    "incorrect api key",
    "permission_denied",
    "limit: 0",
)


class FatalApiError(RuntimeError):
    """An error that will fail identically on every retry."""


def is_fatal(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(sign in text for sign in FATAL_SIGNS)


def with_retries(fn, *, retries: int = 3, label: str = "", verbose: bool = False):
    """Call fn(), retrying transient API failures with exponential backoff."""
    delay = 4.0
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as exc:
            if is_fatal(exc):
                raise FatalApiError(str(exc)) from exc
            if attempt == retries:
                raise
            if verbose:
                print(
                    f"  {label}attempt {attempt} failed ({str(exc)[:160]}); "
                    f"retrying in {delay:.0f}s",
                    file=sys.stderr,
                )
            time.sleep(delay)
            delay *= 2
    raise AssertionError("unreachable")


def extract_json(text: str) -> dict:
    """Parse a model response that should be JSON but may wear a code fence."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        return json.loads(text[start : end + 1])
