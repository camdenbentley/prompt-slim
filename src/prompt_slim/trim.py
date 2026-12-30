"""Create a conservative trimmed copy of a prompt."""

from __future__ import annotations

import argparse
import difflib
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .core import (
    _BULLET, _FENCE, _HEADING, _SENT_SPLIT,
    estimate_tokens,
)


@dataclass
class Change:
    line: int
    kind: str
    text: str
    related_line: Optional[int] = None


@dataclass
class TrimResult:
    text: str
    changes: list[Change] = field(default_factory=list)
    before_tokens: int = 0
    after_tokens: int = 0


_RITUALS = [
    re.compile(p, re.I)
    for p in (
        r"(?:please[, ]+)?(?:let's |let us )?think step[- ]by[- ]step(?: before (?:answering|responding|replying))?",
        r"(?:please[, ]+)?take a deep breath(?: and think step[- ]by[- ]step)?",
        r"(?:please[, ]+)?double[- ]?check your (?:work|answer|output|response)(?: (?:carefully|again|twice))?(?: before (?:answering|responding|replying))?",
        r"(?:please[, ]+)?(?:verify|check|review) your (?:work|answer|output|response) (?:again|carefully|twice)",
        r"(?:please[, ]+)?re-?read (?:the|your) (?:instructions|prompt)(?: carefully)?",
        r"this is (?:very|extremely|really) important",
        r"i(?:'ll| will) tip you(?: \$\d+)?(?: for a perfect answer)?",
    )
]


def _key(text: str) -> str:
    # Preserve punctuation and symbols inside instructions: C++ and C# are different.
    value = " ".join(text.casefold().replace("\u2019", "'").split())
    return re.sub(r"[.!]+$", "", value).strip()


def _indent(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def _near(a: str, b: str) -> bool:
    # Only remove minor variations made from optional wording.
    optional = {"please", "always", "you", "should", "must", "make", "sure", "to", "the", "a", "an"}
    def signature(s: str):
        # Keep punctuation attached to tokens so that meaningful symbols are not lost.
        return [w for w in _key(s).split() if w not in optional]
    sa, sb = signature(a), signature(b)
    if len(sa) < 2 or sa != sb:
        return False
    return True


def _split_bytes_lines(text: str) -> list[tuple[str, str]]:
    result = []
    # Match str.splitlines(), which is used by the analysis engine.
    for raw in text.splitlines(keepends=True):
        body = raw.splitlines()[0] if raw.splitlines() else ""
        result.append((body, raw[len(body):]))
    return result


def trim(text: str, remove_rituals: bool = True, near_duplicates: bool = False, config=None) -> TrimResult:
    lines = _split_bytes_lines(text)
    custom_rituals = {_key(p) for p in config.ritual_phrases} if config is not None else set()
    allowed = {_key(p) for p in config.allowed_phrases} if config is not None else set()
    changes: list[Change] = []
    kept: dict[tuple[int, str], int] = {}
    retained: list[tuple[int, str, int]] = []
    section = 0
    in_fence = False
    in_comment = False
    front_end = -1
    if lines and lines[0][0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i][0].strip() in ("---", "..."):
                front_end = i
                break

    output: list[str] = []
    for i, (line, ending) in enumerate(lines):
        lineno = i + 1
        protected = i <= front_end
        if not protected and _FENCE.match(line):
            in_fence = not in_fence
            protected = True
        elif in_fence:
            protected = True
        if not protected and (in_comment or "<!--" in line):
            start = line.rfind("<!--")
            end = line.rfind("-->")
            if start > end:
                in_comment = True
            elif end > start and "-->" in line:
                in_comment = False
            protected = True

        stripped = line.strip()
        if not protected:
            if _HEADING.match(line) or re.fullmatch(r"</?[A-Za-z_][\w-]*>", stripped):
                section += 1
                protected = True

        bullet = _BULLET.match(line)
        if not protected and (
            stripped.startswith((">", "|"))
            or (not bullet and (line.startswith("    ") or line.startswith("\t")))
        ):
            protected = True

        has_children = False
        if not protected and bullet:
            for following, _ in lines[i + 1:]:
                if not following.strip():
                    continue
                has_children = _indent(following) > _indent(line)
                break

        if protected or not stripped or has_children:
            # A nested continuation may also belong to a preceding instruction;
            # retain protected content exactly.
            output.append(line + ending)
            continue

        prefix = line[:bullet.end()] if bullet else line[:len(line) - len(line.lstrip())]
        body = line[len(prefix):]
        if bullet:
            spans = [(0, len(body))]
        else:
            spans = []
            start = 0
            for m in _SENT_SPLIT.finditer(body):
                spans.append((start, m.start()))
                start = m.end()
            spans.append((start, len(body)))

        removed: list[int] = []
        for index, (start, end) in enumerate(spans):
            unit = body[start:end].strip()
            if not unit:
                continue
            key = _key(unit)
            related = kept.get((section, key))
            if related is None and near_duplicates:
                related = next(
                    (ln for sec, previous, ln in retained if sec == section and _near(previous, unit)),
                    None,
                )
            if related is not None:
                changes.append(Change(lineno, "duplicate", unit, related))
                removed.append(index)
                continue
            ritual = _key(unit)
            if remove_rituals and ritual not in allowed and (
                ritual in custom_rituals or any(p.fullmatch(ritual) for p in _RITUALS)
            ):
                changes.append(Change(lineno, "ritual", unit))
                removed.append(index)
                continue
            kept[(section, key)] = lineno
            retained.append((section, unit, lineno))

        if not removed:
            output.append(line + ending)
        elif len(removed) == len(spans):
            pass
        else:
            remaining = [body[s:e].strip() for j, (s, e) in enumerate(spans) if j not in removed]
            output.append(prefix + " ".join(x for x in remaining if x) + ending)

    if not changes:
        return TrimResult(text, [], estimate_tokens(text), estimate_tokens(text))

    result = "".join(output)
    return TrimResult(result, changes, estimate_tokens(text), estimate_tokens(result))


def _same(a: Path, b: Path) -> bool:
    if a.exists() and b.exists() and os.path.samefile(a, b):
        return True
    return a.resolve() == b.resolve()


def run_trim(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="prompt-slim trim",
        description="Create a trimmed copy of a prompt by removing duplicate instructions and standalone ritual phrases.",
    )
    p.add_argument("path", help="Prompt file, or '-' for stdin.")
    p.add_argument("-o", "--output", metavar="FILE", help="Write the trimmed copy to FILE instead of stdout.")
    p.add_argument("--diff", action="store_true", help="Show a unified diff instead of the trimmed prompt.")
    p.add_argument("--keep-rituals", action="store_true", help="Remove only duplicate instructions.")
    p.add_argument("--near-duplicates", action="store_true",
                   help="Also remove duplicates that differ only in optional words such as 'please' or 'always'.")
    p.add_argument("--force", action="store_true", help="Overwrite an existing output file, never the input.")
    p.add_argument("--quiet", action="store_true", help="Hide the savings summary on stderr.")
    cfg = p.add_mutually_exclusive_group()
    cfg.add_argument("--config", metavar="FILE", help="Load custom and allowed phrases from a configuration file.")
    cfg.add_argument("--no-config", action="store_true", help="Do not load the default configuration file.")
    args = p.parse_args(argv)
    if args.diff and args.output:
        p.error("--diff and --output cannot be used together")
    try:
        if args.path == "-":
            source = sys.stdin.read()
        else:
            with Path(args.path).open("r", encoding="utf-8-sig", newline="") as f:
                source = f.read()
        from .config import load_config
        settings = load_config(args.config, disabled=args.no_config)
        result = trim(source, remove_rituals=not args.keep_rituals, near_duplicates=args.near_duplicates,
                      config=settings)
        if args.diff:
            diff = difflib.unified_diff(
                source.splitlines(keepends=True), result.text.splitlines(keepends=True),
                fromfile=args.path if args.path != "-" else "stdin",
                tofile="trimmed",
            )
            for d in diff:
                sys.stdout.write(d)
                if not d.endswith(("\n", "\r")):
                    sys.stdout.write("\n\\ No newline at end of file\n")
        elif args.output:
            dest = Path(args.output)
            if args.path != "-" and _same(dest, Path(args.path)):
                raise ValueError(f"{dest}: refusing to overwrite the input prompt")
            if settings.path and _same(dest, Path(settings.path)):
                raise ValueError(f"{dest}: refusing to overwrite the configuration file")
            if dest.is_symlink():
                raise ValueError(f"{dest}: refusing to write through a symbolic link")
            if dest.exists() and not args.force:
                raise ValueError(f"{dest}: already exists; use --force to overwrite")
            fd, tmp = tempfile.mkstemp(prefix=".prompt-slim-", dir=str(dest.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                    f.write(result.text)
                if dest.exists():
                    os.chmod(tmp, dest.stat().st_mode & 0o777)
                else:
                    os.chmod(tmp, 0o644)
                if args.force:
                    os.replace(tmp, dest)
                else:
                    # Hard-link creation fails if another process created the destination.
                    os.link(tmp, dest)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        else:
            sys.stdout.write(result.text)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"prompt-slim: {exc}", file=sys.stderr)
        return 2
    if not args.quiet:
        print(
            f"prompt-slim: removed {len(result.changes)} instruction(s); "
            f"~{result.before_tokens} -> ~{result.after_tokens} tokens. Review the result before using it.",
            file=sys.stderr,
        )
        for c in result.changes:
            detail = f"duplicate of line {c.related_line}" if c.kind == "duplicate" else "ritual"
            print(f"  line {c.line}: {detail}: {c.text}", file=sys.stderr)
    return 0
