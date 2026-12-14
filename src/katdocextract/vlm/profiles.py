"""Model profiles: everything model-specific lives in YAML, nothing in the core."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from katdocextract.config import Settings

_PKG = Path(__file__).resolve().parent.parent
PROFILE_DIR = _PKG / "profiles"
DEFAULT_PROMPT = _PKG / "prompts" / "ocr_page.md"


@dataclass(frozen=True)
class Profile:
    name: str
    model: str
    system_prompt: str | None
    page_prompt: str
    reasoning_effort: str
    extra_body: dict[str, Any]
    max_image_edge_px: int
    max_tokens: int
    strip_patterns: tuple[re.Pattern[str], ...] = field(default_factory=tuple)
    orientation_prompt: str = ""  # empty: the model is never asked about page orientation
    describe_prompt: str = ""  # empty: pictures without text are not described


ORIENTATION_PROMPT = (
    "Das Bild zeigt dieselbe Seite viermal in unterschiedlicher Drehung, beschriftet mit A, B, C und D. "
    "In welchem Feld steht der Text aufrecht und ist normal lesbar? Antworte nur mit dem Buchstaben."
)


DESCRIBE_PROMPT = (
    "Beschreibe sachlich in ein bis drei Sätzen, was diese Abbildung zeigt. "
    "Keine Vermutungen, keine Diagnosen, keine Einleitung."
)


def split_prompt(text: str) -> tuple[str, str]:
    """A prompt file is `<system prompt>\\n---\\n<page prompt>`."""
    system, sep, page = text.partition("\n---\n")
    if not sep:
        raise ValueError("Prompt file needs a system part and a page part separated by a line '---'.")
    return system.strip(), page.strip()


def load_profile(settings: Settings) -> Profile:
    """Precedence: explicitly set environment variable > profile file > built-in default."""
    name = settings.vlm_profile or "default"
    path = Path(name) if name.endswith((".yaml", ".yml")) else PROFILE_DIR / f"{name}.yaml"
    if not path.is_file():
        known = sorted(p.stem for p in PROFILE_DIR.glob("*.yaml"))
        raise RuntimeError(f"Unknown VLM_PROFILE '{name}'. Available: {', '.join(known)}")
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    explicit = settings.model_fields_set

    def pick(key: str, env_field: str) -> Any:
        if env_field in explicit or key not in raw:
            return getattr(settings, env_field)
        return raw[key]

    prompt_file = settings.ocr_prompt_file or (raw.get("prompt_file") and Path(raw["prompt_file"])) or DEFAULT_PROMPT
    system, page = split_prompt(Path(prompt_file).read_text(encoding="utf-8"))
    if "page_prompt" in raw and settings.ocr_prompt_file is None:
        page = str(raw["page_prompt"])
    if "system_prompt" in raw and settings.ocr_prompt_file is None:
        system = str(raw["system_prompt"])

    extra = dict(raw.get("extra_body") or {})
    extra.update(settings.vlm_extra_body)  # per-key override from the environment
    return Profile(
        name=str(raw.get("name", path.stem)),
        model=settings.vlm_model or str(raw.get("model", "")),
        system_prompt=system if raw.get("use_system_prompt", True) else None,
        page_prompt=page,
        reasoning_effort=str(pick("reasoning_effort", "vlm_reasoning_effort") or ""),
        extra_body=extra,
        max_image_edge_px=int(pick("max_image_edge_px", "max_image_edge_px")),
        max_tokens=int(pick("max_tokens", "vlm_max_tokens")),
        strip_patterns=tuple(re.compile(p, re.DOTALL) for p in raw.get("strip_patterns") or []),
        orientation_prompt=str(raw.get("orientation_prompt", ORIENTATION_PROMPT))
        if settings.orientation_detection
        else "",
        describe_prompt=str(raw.get("describe_prompt", DESCRIBE_PROMPT)) if settings.describe_figures else "",
    )
