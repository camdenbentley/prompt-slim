"""Analysis engine for prompt-slim.

The engine splits a prompt into instruction units (list items, sentences,
paragraph lines), then runs a set of static checks over them. It also pulls
out rules that a plain script can enforce on model output, such as banned
words, length limits and required output formats.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from typing import Iterable, Optional

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
SEVERITY_WEIGHT = {"error": 12, "warning": 5, "info": 1}


@dataclass
class Unit:
    line: int
    text: str
    kind: str  # "bullet", "sentence", "heading"
    section: str = ""


@dataclass
class Finding:
    code: str
    severity: str
    line: int
    message: str
    hint: str
    excerpt: str = ""
    related_line: int | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        if d["related_line"] is None:
            del d["related_line"]
        return d


@dataclass
class ExtractedRule:
    kind: str
    value: object
    line: int
    source: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Report:
    path: str
    words: int
    est_tokens: int
    units: int
    score: int
    findings: list[Finding] = field(default_factory=list)
    rules: list[ExtractedRule] = field(default_factory=list)

    def counts(self) -> dict:
        c = {"error": 0, "warning": 0, "info": 0}
        for f in self.findings:
            c[f.severity] += 1
        return c

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "words": self.words,
            "est_tokens": self.est_tokens,
            "instructions": self.units,
            "score": self.score,
            "counts": self.counts(),
            "findings": [f.to_dict() for f in self.findings],
            "extracted_rules": [r.to_dict() for r in self.rules],
        }


CHECKS = {
    "PS001": ("warning", "Prompt is long; long prompts cost tokens on every call and bury the important rules."),
    "PS002": ("warning", "Duplicated or near-duplicated instruction."),
    "PS003": ("error", "Two instructions appear to contradict each other."),
    "PS004": ("warning", "Vague instruction that gives the model nothing concrete to follow."),
    "PS005": ("info", "Ritual or legacy scaffolding that newer models rarely need."),
    "PS006": ("info", "Shouting: ALL-CAPS emphasis or runs of exclamation marks."),
    "PS007": ("info", "Negative-only instruction; say what to do instead."),
    "PS008": ("info", "Threats, bribes or emotional pressure."),
    "PS009": ("info", "Enforceable output rule that could move out of the prompt into a deterministic check."),
    "PS010": ("warning", "Placeholder left unfilled."),
    "PS011": ("warning", "High share of negative instructions ('don't', 'never', 'avoid')."),
}

# ---------------------------------------------------------------- splitting

_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)]|[a-zA-Z][.)])\s+")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")
_FENCE = re.compile(r"^\s*(?:```|~~~)")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[<])")


def split_units(text: str) -> list[Unit]:
    """Split prompt text into instruction units with 1-based line numbers.

    Lines inside fenced code blocks are skipped (examples are not instructions).
    Structural tags such as <rules> on their own line start a new section.
    """
    units: list[Unit] = []
    section = ""
    in_fence = False
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence or not line.strip():
            continue
        h = _HEADING.match(line)
        if h:
            section = h.group(1).strip()
            continue
        stripped = line.strip()
        if re.fullmatch(r"</?[A-Za-z_][\w-]*>", stripped):
            section = stripped.strip("</>")
            continue
        body = _BULLET.sub("", line).strip()
        if _BULLET.match(line):
            units.append(Unit(lineno, body, "bullet", section))
            continue
        for sent in _SENT_SPLIT.split(body):
            sent = sent.strip()
            if sent:
                units.append(Unit(lineno, sent, "sentence", section))
    return units


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 characters per token for English)."""
    return max(0, round(len(text) / 4))


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


# ---------------------------------------------------------------- helpers

_STOP = {
    "a", "an", "the", "to", "of", "and", "or", "in", "on", "for", "with", "your",
    "you", "is", "are", "be", "it", "that", "this", "as", "at", "by", "from",
    "please", "always", "should", "must", "do", "make", "sure", "will", "can",
}


def _norm(s: str) -> str:
    s = s.lower()
    s = s.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"[^a-z0-9' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _content_tokens(s: str) -> set[str]:
    return {_stem(w) for w in _norm(s).split() if w not in _STOP}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _excerpt(s: str, n: int = 110) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1] + "\u2026"


_NEG = re.compile(
    r"\b(?:do not|don't|dont|never|avoid|refrain from|no longer|must not|mustn't|"
    r"should not|shouldn't|cannot|can't|stop|without using|omit)\b",
    re.I,
)
_POS_FORCE = re.compile(r"\b(?:always|must|make sure|ensure|be sure to|remember to)\b", re.I)


def _is_negative(s: str) -> bool:
    return bool(_NEG.search(s))


# ---------------------------------------------------------------- checks

VAGUE_PATTERNS = [
    (r"\bfollow (?:the )?best practices\b", "name the specific practices"),
    (r"\bbe (?:helpful|good|great|nice|professional|creative|smart|clear)\b", "describe what that looks like for this task"),
    (r"\buse (?:your )?(?:best|good) judg(?:e)?ment\b", "give the decision rule instead"),
    (r"\bdo (?:your|the) best\b", "state the success criteria"),
    (r"\b(?:high|good|best|top)[- ]quality\b", "define quality with concrete criteria"),
    (r"\bas (?:appropriate|needed|necessary)\b", "say when it is appropriate"),
    (r"\b(?:etc\.?|and so on)\s*$", "list the remaining items or drop the trailing 'etc.'"),
    (r"\bmake it (?:pop|great|better|nice|engaging)\b", "describe the desired result concretely"),
    (r"\bkeep (?:it|things) (?:simple|clean)\b", "say what simple means (length, structure)"),
    (r"\bwrite (?:well|nicely)\b", "give style criteria"),
    (r"\b(?:properly|appropriately|correctly)\s*[.!]?$", "say what that means here"),
]

RITUAL_PATTERNS = [
    (r"\b(?:let's |let us )?think step[- ]by[- ]step\b", "Modern reasoning models plan internally; test removing this."),
    (r"\btake a deep breath\b", "Emotional prompting tricks rarely help current models."),
    (r"\bdouble[- ]?check (?:your|the|all)\b", "Verification rituals add tokens and latency; enforce correctness with tests instead."),
    (r"\b(?:verify|check|review) (?:your|the) (?:work|answer|output|response) (?:again|carefully|twice)\b", "Verification rituals add cost; prefer an external check."),
    (r"\bre-?read (?:the|your) (?:instructions|prompt)\b", "Usually unnecessary for current models."),
    (r"\byou are (?:a |an )?(?:world[- ]class|world's best|leading|top|expert|renowned)\b", "Role superlatives rarely change output quality; describe the task instead."),
    (r"\bthis is (?:very|extremely|really) important\b", "Emphasis filler; state the rule once, clearly."),
    (r"\bif you (?:don't|do not|fail)\b.*\b(?:fired|penalty|die|killed|lose)\b", "Threats are noise; state the requirement."),
    (r"\bi(?:'ll| will) tip you\b", "Bribes are noise; state the requirement."),
]

PRESSURE_PATTERNS = [
    r"\bi(?:'ll| will) tip you\b",
    r"\byou(?:'ll| will) (?:be fired|lose your job)\b",
    r"\bmy (?:job|career|life) depends on\b",
    r"\b(?:someone|people) will die\b",
]

PLACEHOLDER_PATTERNS = [
    r"\{\{\s*[\w.-]+\s*\}\}",
    r"(?<!\$)\{\s*[A-Za-z_][\w.-]*\s*\}",
    r"\[(?:INSERT|YOUR|TODO|PLACEHOLDER|ADD)[^\]\n]{0,40}\]",
    r"<\s*(?:INSERT|YOUR|TODO|PLACEHOLDER)[^>\n]{0,40}>",
    r"\bTODO\b",
    r"\bXXX+\b",
    r"\bTBD\b",
]

CONTRADICTION_PAIRS = [
    (r"\b(?:be|keep (?:it|answers?|responses?)|respond) (?:concise|brief|short)\b|\bshort answers?\b|\bin (?:one|1) (?:sentence|line)\b",
     r"\b(?:be|provide|give|write) (?:a |an )?(?:detailed|comprehensive|thorough|exhaustive|in[- ]depth)\b|\bexplain (?:everything|in detail)\b|\bas much detail as possible\b",
     "concise vs. detailed"),
    (r"\b(?:use|format (?:in|with|as)|respond (?:in|with)) markdown\b",
     r"\b(?:no|without|don't use|do not use|avoid|never use) markdown\b|\bplain text only\b|\brespond in plain text\b",
     "markdown vs. plain text"),
    (r"\b(?:output|respond|return|reply)(?: only| strictly)? (?:in|with|as) (?:valid )?json\b|\bjson only\b",
     r"\b(?:no|don't use|do not use|avoid|never) json\b",
     "JSON vs. no JSON"),
    (r"\buse (?:bullet points|bullets|lists)\b|\bformat (?:as|in) (?:a )?(?:bullet|list)",
     r"\b(?:no|avoid|don't use|do not use|never use|without) (?:bullet points|bullets|lists)\b|\bprose only\b",
     "lists vs. prose"),
    (r"\b(?:use|include) emojis?\b",
     r"\b(?:no|avoid|don't use|do not use|never use|without) emojis?\b",
     "emojis vs. no emojis"),
    (r"\bask (?:clarifying|follow[- ]up) questions\b",
     r"\b(?:don't|do not|never|avoid) ask(?:ing)? (?:clarifying |follow[- ]up )?questions\b",
     "ask questions vs. don't ask questions"),
    (r"\b(?:use|write in) (?:british|uk) (?:english|spelling)\b",
     r"\b(?:use|write in) (?:american|us) (?:english|spelling)\b",
     "British vs. American spelling"),
]

_CAPS_OK = {"JSON", "HTML", "YAML", "HTTP", "HTTPS", "TODO", "NULL", "TRUE", "FALSE", "CSV", "XML", "SQL", "API", "URL", "MUST", "NEVER", "NOT", "ONLY", "ALWAYS"}


def _check_length(text: str, max_tokens: int) -> list[Finding]:
    est = estimate_tokens(text)
    if est <= max_tokens:
        return []
    sev = "error" if est > max_tokens * 2 else "warning"
    return [Finding("PS001", sev, 1,
                    f"Prompt is about {est} tokens ({word_count(text)} words); threshold is {max_tokens}.",
                    "Move reference material out, delete rules added for older models, and move enforceable style rules into code (see extracted rules).")]


def _check_duplicates(units: list[Unit], threshold: float = 0.7) -> list[Finding]:
    out: list[Finding] = []
    toks = [_content_tokens(u.text) for u in units]
    norms = [_norm(u.text) for u in units]
    reported: set[int] = set()
    for i in range(len(units)):
        if i in reported or len(toks[i]) < 2:
            continue
        for j in range(i + 1, len(units)):
            if j in reported or len(toks[j]) < 2:
                continue
            exact = norms[i] == norms[j]
            sim = 1.0 if exact else _jaccard(toks[i], toks[j])
            if sim >= threshold:
                if _is_negative(units[i].text) != _is_negative(units[j].text):
                    continue
                reported.add(j)
                label = "Duplicate" if exact else f"Near-duplicate ({int(sim * 100)}% overlap)"
                out.append(Finding("PS002", "warning", units[j].line,
                                   f"{label} of the instruction on line {units[i].line}.",
                                   "Keep one copy. Repeated rules add tokens without adding force.",
                                   _excerpt(units[j].text), related_line=units[i].line))
    return out


def _check_contradictions(units: list[Unit], extra: Optional[list] = None) -> list[Finding]:
    out: list[Finding] = []
    seen: set[tuple[int, int, str]] = set()
    for pa, pb, label in list(CONTRADICTION_PAIRS) + list(extra or []):
        ra, rb = re.compile(pa, re.I), re.compile(pb, re.I)
        a_hits = [u for u in units if ra.search(u.text) and not rb.search(u.text)]
        b_hits = [u for u in units if rb.search(u.text)]
        if label.startswith("concise"):
            a_hits = [u for u in a_hits if not _is_negative(u.text)]
        for a in a_hits:
            for b in b_hits:
                key = (min(a.line, b.line), max(a.line, b.line), label)
                if key in seen or a is b:
                    continue
                seen.add(key)
                out.append(Finding("PS003", "error", b.line,
                                   f"Possible contradiction ({label}) with line {a.line}: \"{_excerpt(a.text, 70)}\"",
                                   "Decide which rule wins, or scope each one (e.g. 'brief by default, detailed when asked').",
                                   _excerpt(b.text), related_line=a.line))
    action = re.compile(
        r"\b(?:use|include|mention|add|write|say|start with|end with)\s+(?:the\s+)?(?:word\s+|phrase\s+)?[\"'\u201c]?([\w][\w '\-]{1,40}?)[\"'\u201d]?(?=[.,;:!?]|\s+(?:in|when|for|at|to)\b|$)",
        re.I,
    )
    pos: dict[str, Unit] = {}
    neg: dict[str, Unit] = {}
    for u in units:
        m = action.search(u.text)
        if not m:
            continue
        obj = _norm(m.group(1))
        if not obj or obj in _STOP or len(obj) < 3:
            continue
        if _is_negative(u.text):
            neg.setdefault(obj, u)
        elif _POS_FORCE.search(u.text):
            pos.setdefault(obj, u)
    for obj, pu in pos.items():
        nu = neg.get(obj)
        if nu is not None and nu is not pu:
            out.append(Finding("PS003", "error", nu.line,
                               f"'{obj}' is required on line {pu.line} but forbidden here.",
                               "Remove one of the two rules or scope them to different cases.",
                               _excerpt(nu.text), related_line=pu.line))
    return out


def _dedupe_contradictions(findings: list[Finding]) -> list[Finding]:
    """Keep one contradiction per pair of lines."""
    seen: set[frozenset[int]] = set()
    out: list[Finding] = []
    for f in findings:
        key = frozenset({f.line, f.related_line if f.related_line is not None else -1})
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def _check_patterns(units: list[Unit]) -> list[Finding]:
    out: list[Finding] = []
    vague = [(re.compile(p, re.I), h) for p, h in VAGUE_PATTERNS]
    ritual = [(re.compile(p, re.I), h) for p, h in RITUAL_PATTERNS]
    pressure = [re.compile(p, re.I) for p in PRESSURE_PATTERNS]
    placeholders = [re.compile(p) for p in PLACEHOLDER_PATTERNS]
    for u in units:
        for rx, hint in vague:
            m = rx.search(u.text)
            if m:
                out.append(Finding("PS004", "warning", u.line, f"Vague instruction: \"{m.group(0).strip()}\".",
                                   f"Replace it: {hint}.", _excerpt(u.text)))
                break
        for rx, hint in ritual:
            m = rx.search(u.text)
            if m:
                out.append(Finding("PS005", "info", u.line, f"Ritual/legacy phrasing: \"{m.group(0).strip()}\".",
                                   hint, _excerpt(u.text)))
                break
        letters = [c for c in u.text if c.isalpha()]
        no_ph = u.text
        for prx in placeholders:
            no_ph = prx.sub(" ", no_ph)
        caps_words = [w for w in re.findall(r"\b[A-Z]{4,}\b", no_ph) if w not in _CAPS_OK]
        letters = [c for c in no_ph if c.isalpha()]
        if (len(letters) >= 12 and sum(c.isupper() for c in letters) / len(letters) > 0.8) or "!!" in u.text or len(caps_words) >= 2:
            out.append(Finding("PS006", "info", u.line, "Shouting emphasis (ALL CAPS or '!!').",
                               "Current models follow plainly stated rules; caps mostly add tokens.", _excerpt(u.text)))
        if any(rx.search(u.text) for rx in pressure):
            out.append(Finding("PS008", "info", u.line, "Threat, bribe or emotional pressure.",
                               "Remove it; it adds tokens and doesn't reliably improve results.", _excerpt(u.text)))
        for rx in placeholders:
            m = rx.search(u.text)
            if m:
                out.append(Finding("PS010", "warning", u.line, f"Unfilled placeholder: {m.group(0)}",
                                   "Fill it in, or make it an explicit template variable you render on purpose.", _excerpt(u.text)))
                break
    return out


def _check_negative_share(units: list[Unit]) -> list[Finding]:
    instr = [u for u in units if len(u.text.split()) >= 3]
    if len(instr) < 5:
        return []
    negs = [u for u in instr if _is_negative(u.text)]
    share = len(negs) / len(instr)
    out: list[Finding] = []
    if share > 0.5:
        out.append(Finding("PS011", "warning", negs[0].line,
                           f"{len(negs)} of {len(instr)} instructions ({int(share * 100)}%) are negative.",
                           "Rewrite the most important ones as positive instructions that say what to do instead."))
    for u in negs:
        if re.search(r"\b(?:instead|rather than|prefer)\b", u.text, re.I):
            continue
        if len(u.text.split()) <= 14:
            out.append(Finding("PS007", "info", u.line, "Negative-only instruction.",
                               "Add the preferred alternative, e.g. \"Don't use jargon; use plain words a customer knows.\"",
                               _excerpt(u.text)))
    return out


# ---------------------------------------------------------------- rule extraction

_Q = r"[\"'\u201c\u2018]"
_QE = r"[\"'\u201d\u2019]"
_INNER = r"([^\"'\u201c\u201d\u2018\u2019\n]{2,60})"
_BANNED = re.compile(
    r"\b(?:never|do not|don't|dont|avoid|refrain from|no|stop|must not|shouldn't|should not)\s+"
    r"(?:ever\s+)?(?:(?:use|using|say|saying|write|writing|include|including|mention|output)\s+)?(?=(?:the\s+)?(?:words?|phrases?|terms?|expressions?)|[\"'“‘])"
    r"(?:the\s+)?(?:words?|phrases?|terms?|expressions?)?\s*:?\s*" + _Q + _INNER + _QE,
    re.I,
)
_BANNED_LIST = re.compile(
    r"\b(?:banned|forbidden)(?:\s+(?:words|phrases|terms))?\s*:\s*(.+)$"
    r"|\b(?:never use|do not use|don't use|avoid)\s+(?:these\s+)?(?:words|phrases|terms)\s*:\s*(.+)$",
    re.I,
)
_REQUIRED = re.compile(
    r"\b(?:always|must|make sure to|be sure to)\s+(?:include|mention|say|use|contain)\s+"
    r"(?:the\s+)?(?:words?|phrases?)?\s*:?\s*" + _Q + _INNER + _QE,
    re.I,
)
_MAX_WORDS = re.compile(r"\b(?:no more than|at most|under|fewer than|less than|maximum(?: of)?|max|within|limit(?:ed)? to|up to)\s+(\d{1,5})\s+words\b|\b(\d{1,5})\s+words?\s+(?:or (?:less|fewer)|max(?:imum)?)\b", re.I)
_MAX_CHARS = re.compile(r"\b(?:no more than|at most|under|fewer than|less than|maximum(?: of)?|max|within|limit(?:ed)? to|up to)\s+(\d{1,6})\s+characters\b|\b(\d{1,6})\s+characters?\s+(?:or (?:less|fewer)|max(?:imum)?)\b", re.I)
_MAX_SENT = re.compile(r"\b(?:no more than|at most|maximum(?: of)?|max|in|within|up to)\s+(\d{1,3}|one|two|three|four|five)\s+sentences?\b|\b(\d{1,3}|one|two|three)\s+sentences?\s+(?:or (?:less|fewer)|max(?:imum)?)\b", re.I)
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_JSON = re.compile(r"\b(?:output|respond|return|reply|answer|provide)(?:\s+\w+){0,2}\s+(?:in|with|as)\s+(?:valid\s+|a\s+)?json\b|\bjson[- ]only\b|\bonly\s+(?:valid\s+)?json\b|\bvalid json\b", re.I)
_NO_MD = re.compile(r"\b(?:no|without|don't use|do not use|avoid|never use) markdown\b|\bplain text only\b|\b(?:respond|reply|answer|write) in plain text\b", re.I)
_NO_EMOJI = re.compile(r"\b(?:no|without|don't use|do not use|avoid|never use) emojis?\b", re.I)
_EM_DASH = re.compile("\\b(?:no|without|don't use|do not use|avoid|never use)\\s+(?:em[- ]?dashes|\u2014)\\b", re.I)
_EM_DASH_MAX = re.compile(r"\b(?:at most|no more than|max(?:imum)?(?: of)?)\s+(\d+|one|two|three)\s+em[- ]?dash(?:es)?\b", re.I)
_NO_EXCLAIM = re.compile(r"\b(?:no|don't use|do not use|avoid|never use) exclamation (?:marks|points)\b", re.I)


def _to_int(s: str) -> int:
    s = s.lower()
    return _NUM_WORDS.get(s, int(s) if s.isdigit() else 0)


def extract_rules(units: list[Unit]) -> list[ExtractedRule]:
    rules: list[ExtractedRule] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: object, u: Unit) -> None:
        key = (kind, json.dumps(value, sort_keys=True).lower())
        if key not in seen:
            seen.add(key)
            rules.append(ExtractedRule(kind, value, u.line, u.text))

    for u in units:
        t = u.text
        for m in _BANNED.finditer(t):
            add("banned_phrase", m.group(1).strip(), u)
        m = _BANNED_LIST.search(t)
        if m and not _BANNED.search(t):
            rest = m.group(1) or m.group(2) or ""
            items = [x.strip(" .\"'\u201c\u201d\u2018\u2019") for x in re.split(r",|;|\band\b", rest)]
            for it in items:
                if 1 < len(it) <= 40 and len(it.split()) <= 5:
                    add("banned_phrase", it, u)
        for m in _REQUIRED.finditer(t):
            if not _is_negative(t[: m.start() + 6]):
                add("required_phrase", m.group(1).strip(), u)
        m = _MAX_WORDS.search(t)
        if m:
            add("max_words", int(m.group(1) or m.group(2)), u)
        m = _MAX_CHARS.search(t)
        if m:
            add("max_chars", int(m.group(1) or m.group(2)), u)
        m = _MAX_SENT.search(t)
        if m:
            n = _to_int(m.group(1) or m.group(2))
            if n:
                add("max_sentences", n, u)
        if _JSON.search(t) and not _is_negative(t):
            add("format", "json", u)
        if _NO_MD.search(t):
            add("format", "plain_text", u)
        if _NO_EMOJI.search(t):
            add("no_emoji", True, u)
        if _EM_DASH.search(t):
            add("max_em_dashes", 0, u)
        m = _EM_DASH_MAX.search(t)
        if m:
            add("max_em_dashes", _to_int(m.group(1)), u)
        if _NO_EXCLAIM.search(t):
            add("max_exclamations", 0, u)
    return rules


def rules_to_config(rules: Iterable[ExtractedRule], source: str = "") -> dict:
    cfg: dict = {"version": 1, "source": source, "banned_phrases": [], "required_phrases": [], "formats": []}
    for r in rules:
        if r.kind == "banned_phrase":
            if r.value not in cfg["banned_phrases"]:
                cfg["banned_phrases"].append(r.value)
        elif r.kind == "required_phrase":
            if r.value not in cfg["required_phrases"]:
                cfg["required_phrases"].append(r.value)
        elif r.kind in {"max_words", "max_chars", "max_sentences", "max_em_dashes", "max_exclamations"}:
            prev = cfg.get(r.kind)
            cfg[r.kind] = r.value if prev is None else min(prev, r.value)
        elif r.kind == "format":
            if r.value not in cfg["formats"]:
                cfg["formats"].append(r.value)
        elif r.kind == "no_emoji":
            cfg["no_emoji"] = True
    return cfg


# ---------------------------------------------------------------- output checking

_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_MD_MARKS = re.compile(r"(^\s{0,3}#{1,6}\s)|(\*\*[^*]+\*\*)|(^\s*[-*+]\s+)|(\[[^\]]+\]\([^)]+\))|(^\s*```)", re.M)


@dataclass
class Violation:
    rule: str
    message: str
    excerpt: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _strip_fence(s: str) -> str:
    m = re.fullmatch(r"\s*```(?:json)?\s*\n(.*?)\n?\s*```\s*", s, re.S)
    return m.group(1) if m else s


def check_output(output: str, cfg: dict) -> list[Violation]:
    v: list[Violation] = []
    low = output.lower()
    for p in cfg.get("banned_phrases", []):
        rx = re.compile(r"(?<!\w)" + re.escape(str(p).lower()) + r"(?!\w)")
        for m in rx.finditer(low):
            start = max(0, m.start() - 30)
            v.append(Violation("banned_phrase", f"Contains banned phrase \"{p}\".", output[start:m.end() + 30].replace("\n", " ")))
    for p in cfg.get("required_phrases", []):
        if str(p).lower() not in low:
            v.append(Violation("required_phrase", f"Missing required phrase \"{p}\"."))
    if cfg.get("max_words") is not None:
        n = word_count(output)
        if n > cfg["max_words"]:
            v.append(Violation("max_words", f"{n} words; limit is {cfg['max_words']}."))
    if cfg.get("max_chars") is not None and len(output) > cfg["max_chars"]:
        v.append(Violation("max_chars", f"{len(output)} characters; limit is {cfg['max_chars']}."))
    if cfg.get("max_sentences") is not None:
        n = len([s for s in re.split(r"(?<=[.!?])\s+", output.strip()) if s.strip()])
        if n > cfg["max_sentences"]:
            v.append(Violation("max_sentences", f"{n} sentences; limit is {cfg['max_sentences']}."))
    if cfg.get("max_em_dashes") is not None:
        n = output.count("\u2014") + len(re.findall(r"\s--\s", output))
        if n > cfg["max_em_dashes"]:
            v.append(Violation("max_em_dashes", f"{n} em dashes; limit is {cfg['max_em_dashes']}."))
    if cfg.get("max_exclamations") is not None:
        n = output.count("!")
        if n > cfg["max_exclamations"]:
            v.append(Violation("max_exclamations", f"{n} exclamation marks; limit is {cfg['max_exclamations']}."))
    if cfg.get("no_emoji") and _EMOJI.search(output):
        v.append(Violation("no_emoji", "Contains emoji."))
    for fmt in cfg.get("formats", []):
        if fmt == "json":
            body = _strip_fence(output)
            try:
                json.loads(body)
            except ValueError as e:
                v.append(Violation("format", f"Output is not valid JSON ({e})."))
        elif fmt == "plain_text":
            if _MD_MARKS.search(output):
                v.append(Violation("format", "Output contains Markdown formatting but plain text was required."))
    return v


# ---------------------------------------------------------------- driver

def _custom_findings(units: list[Unit], findings: list[Finding], config) -> list[Finding]:
    from .config import phrase_regex

    allowed = {" ".join(p.casefold().split()) for p in config.allowed_phrases}

    def normalized(s: str) -> str:
        return " ".join(s.casefold().split())

    result = []
    for f in findings:
        suppressed = False
        if f.code in ("PS004", "PS005"):
            prefix, sep, phrase = f.message.partition(': "')
            if sep and phrase.endswith('".') and normalized(phrase[:-2]) in allowed:
                suppressed = True
        if not suppressed:
            result.append(f)

    existing = {(f.code, f.line, f.excerpt) for f in result}
    categories = (
        ("PS004", "warning", "Vague instruction", config.vague_phrases,
         "Replace this custom vague phrase with a specific instruction."),
        ("PS005", "info", "Ritual/legacy phrasing", config.ritual_phrases,
         "Review whether this custom ritual phrase is still needed."),
    )
    for code, severity, label, phrases, hint in categories:
        patterns = [re.compile(phrase_regex(p), re.I) for p in phrases]
        for u in units:
            for rx in patterns:
                m = rx.search(u.text)
                if m and normalized(m.group(0)) not in allowed:
                    key = (code, u.line, _excerpt(u.text))
                    if key not in existing:
                        result.append(Finding(code, severity, u.line,
                            f'{label}: "{m.group(0).strip()}".', hint, _excerpt(u.text)))
                        existing.add(key)
                        break
    return result


def analyze(text: str, path: str = "<stdin>", max_tokens: int = 800, config=None) -> Report:
    units = split_units(text)
    findings: list[Finding] = []
    findings += _check_length(text, max_tokens)
    findings += _check_duplicates(units)
    findings += _dedupe_contradictions(
        _check_contradictions(units, config.contradictions if config is not None else None))
    findings += _check_patterns(units)
    if config is not None:
        findings = _custom_findings(units, findings, config)
    findings += _check_negative_share(units)
    rules = extract_rules(units)
    for r in rules:
        findings.append(Finding("PS009", "info", r.line,
                                f"Enforceable rule: {r.kind} = {json.dumps(r.value)}.",
                                "Export it with --extract-rules and check outputs with 'prompt-slim check'.",
                                _excerpt(r.source)))
    findings.sort(key=lambda f: (f.line, SEVERITY_ORDER[f.severity], f.code))
    penalty = sum(SEVERITY_WEIGHT[f.severity] for f in findings)
    score = max(0, 100 - penalty)
    return Report(path, word_count(text), estimate_tokens(text), len(units), score, findings, rules)
