"""Load and validate project settings and custom prompt phrases."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .core import CHECKS


@dataclass
class Config:
    path: Optional[str] = None
    max_tokens: int = 800
    min_score: Optional[int] = None
    strict: bool = False
    ignore: list[str] = field(default_factory=list)
    vague_phrases: list[str] = field(default_factory=list)
    ritual_phrases: list[str] = field(default_factory=list)
    allowed_phrases: list[str] = field(default_factory=list)
    contradictions: list[tuple[str, str, str]] = field(default_factory=list)


def phrase_regex(phrase: str) -> str:
    """Match a literal phrase, allowing flexible whitespace."""
    words = phrase.strip().split()
    pattern = r"\s+".join(re.escape(w) for w in words)
    first, last = phrase.strip()[0], phrase.strip()[-1]
    # Non-ASCII scripts such as Chinese do not necessarily separate words with spaces.
    if first.isascii() and (first.isalnum() or first == "_"):
        pattern = r"(?<!\w)" + pattern
    if last.isascii() and (last.isalnum() or last == "_"):
        pattern += r"(?!\w)"
    return pattern


def load_config(path: Optional[str] = None, disabled: bool = False) -> Config:
    if disabled:
        return Config()
    if path is None:
        found = [Path(n) for n in (".prompt-slim.json", ".prompt-slim.toml") if Path(n).exists()]
        if not found:
            return Config()
        if len(found) > 1:
            raise ValueError("both .prompt-slim.json and .prompt-slim.toml exist; select one with --config")
        p = found[0]
    else:
        p = Path(path)
    try:
        raw = p.read_bytes()
        if p.suffix.lower() == ".toml":
            try:
                import tomllib  # type: ignore
            except ImportError:
                raise ValueError(f"{p}: TOML configuration requires Python 3.11 or later; use JSON on Python 3.9 and 3.10")
            data = tomllib.loads(raw.decode("utf-8-sig"))
        elif p.suffix.lower() == ".json":
            data = json.loads(raw.decode("utf-8-sig"))
        else:
            raise ValueError(f"{p}: configuration file must end in .json or .toml")
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{p}: cannot read configuration: {exc}") from exc
    except ValueError as exc:
        if str(exc).startswith(str(p)):
            raise
        raise ValueError(f"{p}: cannot read configuration: {exc}") from exc

    def fail(message: str):
        raise ValueError(f"{p}: {message}")

    if not isinstance(data, dict):
        fail("configuration must be an object")
    known = {
        "max_tokens", "min_score", "strict", "ignore", "vague_phrases",
        "ritual_phrases", "allowed_phrases", "contradictions",
    }
    unknown = sorted(set(data) - known)
    if unknown:
        fail("unknown configuration key(s): " + ", ".join(unknown))
    cfg = Config(path=str(p))
    if "max_tokens" in data:
        v = data["max_tokens"]
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            fail("max_tokens must be a positive integer")
        cfg.max_tokens = v
    if "min_score" in data:
        v = data["min_score"]
        if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 100:
            fail("min_score must be an integer from 0 to 100")
        cfg.min_score = v
    if "strict" in data:
        if not isinstance(data["strict"], bool):
            fail("strict must be true or false")
        cfg.strict = data["strict"]
    for name in ("ignore", "vague_phrases", "ritual_phrases", "allowed_phrases"):
        if name not in data:
            continue
        values = data[name]
        if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
            fail(f"{name} must be a list of non-empty strings")
        values = list(dict.fromkeys(v.strip() for v in values))
        if name == "ignore":
            values = [v.upper() for v in values]
            bad = [v for v in values if v not in CHECKS]
            if bad:
                fail("unknown check code(s): " + ", ".join(bad))
        setattr(cfg, name, values)
    if "contradictions" in data:
        pairs = data["contradictions"]
        if not isinstance(pairs, list):
            fail("contradictions must be a list")
        for i, pair in enumerate(pairs, 1):
            if not isinstance(pair, dict):
                fail(f"contradictions entry {i} must be an object")
            if set(pair) - {"first", "second", "label"}:
                fail(f"contradictions entry {i} has unknown keys")
            for k in ("first", "second"):
                if not isinstance(pair.get(k), str) or not pair[k].strip():
                    fail(f"contradictions entry {i} requires a non-empty '{k}' phrase")
            first, second = pair["first"].strip(), pair["second"].strip()
            label = pair.get("label", f"{first} vs. {second}")
            if not isinstance(label, str) or not label.strip():
                fail(f"contradictions entry {i} label must be a non-empty string")
            if first.casefold() == second.casefold():
                fail(f"contradictions entry {i} must contain two different phrases")
            cfg.contradictions.append((phrase_regex(first), phrase_regex(second), label))
    return cfg
