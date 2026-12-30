# prompt-slim

Audit LLM prompts for bloat, and move the rules a script can enforce out of the prompt and into code.

```bash
pip install .
prompt-slim system_prompt.md
```

**prompt-slim** is a dependency-free Python CLI that reads system prompts, prompt templates, `CLAUDE.md` / `AGENTS.md`-style instruction files and flags the things that make prompts long, contradictory or vague: duplicated rules, instructions that fight each other ("be concise" vs. "be detailed"), "follow best practices"-style filler, legacy rituals ("think step by step", "double-check your work"), shouting, unfilled placeholders, and prompt-stuffed style rules such as banned words or length limits.

Its second half turns those style rules into a **deterministic output check**. `--extract-rules` pulls banned phrases, required phrases, word/character/sentence limits, JSON or plain-text format, emoji and em-dash limits out of the prompt into a small JSON rules file. `prompt-slim check` then tests model outputs against that file, so a style rule becomes a pass/fail check instead of a suggestion the model may ignore. No API keys, no network, no model calls.

## Why

Prompts tend to grow. Every time a model does something annoying, someone adds another rule to the system prompt, and over months the prompt fills with duplicated, outdated or contradictory instructions. Two recent discussions make the case for handling this differently:

- On r/PromptEngineering, a team described [production prompt templates growing past two thousand tokens](https://www.reddit.com/r/PromptEngineering/comments/1yvmm9q/splitting_prompt_instructions_into_a_short/) as stakeholders kept bolting on style rules, until the model started ignoring parts of the prompt. Their fix was to keep the prompt short and run an **offline regex audit** of outputs for pacing, repetitive openers and banned filler phrases, with regression fixtures giving deterministic pass/fail signals.
- Another r/PromptEngineering post argued that ["prompting is a suggestion, a lint rule is a wall"](https://www.reddit.com/r/PromptEngineering/comments/1r5l0dz/instead_of_prompt_engineering_ai_to_write_better/): instead of adding "don't use corporate language" to a prompt, enforce a ban list of AI phrases with a linter.
- In October 2026, coverage of Anthropic's context-engineering guidance reported that [Anthropic removed more than 80% of Claude Code's system prompt](https://www.mindstudio.ai/blog/anthropic-claude-code-system-prompt-cut) for newer models with no measurable drop in evals, and recommended the smallest context that still gets the result. Posts on X picked this up too, e.g. ["Anthropic just told devs to delete a chunk of their agent prompts"](https://x.com/elvismei627/status/2130427087634702653).
- A widely shared X post on [prompt regression suites](https://x.com/AiCamila_/status/2093393603947311550) recommends treating prompts like code: freeze must-not-break cases and compare old and new prompts.

prompt-slim puts those ideas in one small tool: find the bloat, then lift enforceable rules into a check you can run on every output or in CI. Existing prompt linters (for example [prompt-lint](https://github.com/ashwin400/prompt-lint) and [promptlint-mcp](https://github.com/sean-sunagaku/promptlint-mcp)) score prompt text; prompt-slim adds the prompt-to-output-rules step. All code and examples here were written from scratch.

## Install

Requires Python 3.9+.

```bash
git clone https://github.com/camdenbentley/prompt-slim.git
cd prompt-slim
pip install .
# or run without installing:
PYTHONPATH=src python3 -m prompt_slim examples/bloated_system_prompt.md
```

## Usage

### 1. Audit a prompt

```bash
prompt-slim examples/bloated_system_prompt.md
```

```text
examples/bloated_system_prompt.md
     3  warning  PS002  Near-duplicate (71% overlap) of the instruction on line 3.
        > You are a world-class customer support expert.
        hint: Keep one copy. Repeated rules add tokens without adding force.
     3  info     PS005  Ritual/legacy phrasing: "You are a world-class".
        > You are a world-class customer support expert for an online store.
        hint: Role superlatives rarely change output quality; describe the task instead.
     3  info     PS005  Ritual/legacy phrasing: "You are a world-class".
        > You are a world-class customer support expert.
        hint: Role superlatives rarely change output quality; describe the task instead.
     7  warning  PS004  Vague instruction: "follow best practices".
        > Always be helpful and follow best practices.
        hint: Replace it: name the specific practices.
     8  info     PS009  Enforceable rule: max_words = 80.
        > Keep answers under 80 words.
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
     9  info     PS006  Shouting emphasis (ALL CAPS or '!!').
        > NEVER USE EXCLAMATION MARKS!!
        hint: Current models follow plainly stated rules; caps mostly add tokens.
     9  info     PS007  Negative-only instruction.
        > NEVER USE EXCLAMATION MARKS!!
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
     9  info     PS009  Enforceable rule: max_exclamations = 0.
        > NEVER USE EXCLAMATION MARKS!!
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    10  info     PS007  Negative-only instruction.
        > Don't use the word "delve".
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    10  info     PS009  Enforceable rule: banned_phrase = "delve".
        > Don't use the word "delve".
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    11  info     PS007  Negative-only instruction.
        > Avoid the phrase "certainly".
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    11  info     PS009  Enforceable rule: banned_phrase = "certainly".
        > Avoid the phrase "certainly".
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    12  info     PS009  Enforceable rule: banned_phrase = "seamless".
        > Banned phrases: seamless, elevate, game-changer
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    12  info     PS009  Enforceable rule: banned_phrase = "elevate".
        > Banned phrases: seamless, elevate, game-changer
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    12  info     PS009  Enforceable rule: banned_phrase = "game-changer".
        > Banned phrases: seamless, elevate, game-changer
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    13  info     PS007  Negative-only instruction.
        > Do not use emojis.
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    13  info     PS009  Enforceable rule: no_emoji = true.
        > Do not use emojis.
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    14  info     PS009  Enforceable rule: max_em_dashes = 1.
        > Use at most 1 em dash.
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    15  error    PS003  Possible contradiction (markdown vs. plain text) with line 24: "Always use markdown for lists."
        > Do not use markdown.
        hint: Decide which rule wins, or scope each one (e.g. 'brief by default, detailed when asked').
    15  info     PS007  Negative-only instruction.
        > Do not use markdown.
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    15  info     PS009  Enforceable rule: format = "plain_text".
        > Do not use markdown.
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    16  info     PS007  Negative-only instruction.
        > Do not mention competitors.
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    17  info     PS007  Negative-only instruction.
        > Do not apologize.
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    18  info     PS007  Negative-only instruction.
        > Don't repeat the customer's question.
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    19  info     PS007  Negative-only instruction.
        > Never say "unfortunately".
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    19  info     PS009  Enforceable rule: banned_phrase = "unfortunately".
        > Never say "unfortunately".
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    20  info     PS007  Negative-only instruction.
        > Avoid filler words.
        hint: Add the preferred alternative, e.g. "Don't use jargon; use plain words a customer knows."
    23  error    PS003  Possible contradiction (concise vs. detailed) with line 6: "Be concise in every reply."
        > Provide a detailed, comprehensive explanation of every policy.
        hint: Decide which rule wins, or scope each one (e.g. 'brief by default, detailed when asked').
    25  info     PS005  Ritual/legacy phrasing: "Think step by step".
        > Think step by step before answering.
        hint: Modern reasoning models plan internally; test removing this.
    26  info     PS005  Ritual/legacy phrasing: "Double-check your".
        > Double-check your work before responding.
        hint: Verification rituals add tokens and latency; enforce correctness with tests instead.
    28  warning  PS010  Unfilled placeholder: [YOUR NAME]
        > Sign off with "Thanks, [YOUR NAME]".
        hint: Fill it in, or make it an explicit template variable you render on purpose.
    29  info     PS005  Ritual/legacy phrasing: "I'll tip you".
        > I'll tip you $200 for a perfect answer.
        hint: Bribes are noise; state the requirement.
    29  info     PS008  Threat, bribe or emotional pressure.
        > I'll tip you $200 for a perfect answer.
        hint: Remove it; it adds tokens and doesn't reliably improve results.
    32  info     PS009  Enforceable rule: format = "json".
        > Return only valid JSON with keys "reply" and "needs_human".
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
    33  info     PS009  Enforceable rule: required_phrase = "order".
        > Always include the word "order".
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
  score 31/100  |  ~272 tokens, 187 words, 26 instructions  |  2 error(s), 3 warning(s), 30 info  |  13 extractable rule(s)
```

Each finding shows the line, severity, code, the offending text and a fix hint. The summary line gives a score out of 100 (errors cost 12, warnings 5, info 1), an estimated token count (~4 characters per token), and how many rules could be extracted.

A lean prompt scores high:

```text
$ prompt-slim examples/lean_system_prompt.md
examples/lean_system_prompt.md
     3  info     PS009  Enforceable rule: max_sentences = 3.
        > Answer in at most 3 sentences unless the customer asks for steps.
        hint: Export it with --extract-rules and check outputs with 'prompt-slim check'.
  score 99/100  |  ~94 tokens, 70 words, 5 instructions  |  0 error(s), 0 warning(s), 1 info  |  1 extractable rule(s)
```

You can pass several files, a directory (scans `.txt`, `.md`, `.prompt` files recursively), or `-` for stdin.

### Create a trimmed copy

```bash
prompt-slim trim examples/bloated_system_prompt.md --diff
prompt-slim trim system_prompt.md --output system_prompt.trimmed.md
cat system_prompt.md | prompt-slim trim -
```

The `trim` command removes exact duplicate instructions within the same section and standalone ritual phrases such as "Take a deep breath." It keeps the first occurrence and prints the trimmed prompt to standard output, with a summary of removed instructions and estimated token savings on standard error.

- **--keep-rituals** removes only duplicates.
- **--near-duplicates** also removes duplicates that differ only by optional words such as "please", "always", or "you should".
- Code blocks, YAML front matter, comments, quotations, tables, and parent list items are preserved.
- Contradictions and mixed sentences containing useful information are left for manual review.
- Existing output files require **--force**. The input file is never overwritten.

### 2. Extract enforceable rules

```bash
prompt-slim examples/bloated_system_prompt.md --extract-rules rules.json
```

```json
{
  "version": 1,
  "source": "examples/bloated_system_prompt.md",
  "banned_phrases": [
    "delve",
    "certainly",
    "seamless",
    "elevate",
    "game-changer",
    "unfortunately"
  ],
  "required_phrases": [
    "order"
  ],
  "formats": [
    "plain_text",
    "json"
  ],
  "max_words": 80,
  "max_exclamations": 0,
  "no_emoji": true,
  "max_em_dashes": 1
}
```

The rules file is plain JSON; edit it freely, add phrases, or tighten limits. Extraction is heuristic, so review it before relying on it. Note that this example extracts both `plain_text` and `json`, because the prompt itself contradicts itself about Markdown; delete the one you don't want.

### 3. Check model outputs against the rules

```bash
$ prompt-slim check --rules examples/rules.json examples/output_bad.txt examples/output_good.json
FAIL  examples/output_bad.txt
      banned_phrase: Contains banned phrase "delve".  […Certainly! I'd be happy to delve into your question — here is…]
      banned_phrase: Contains banned phrase "certainly".  […Certainly! I'd be happy to delve into y…]
      banned_phrase: Contains banned phrase "seamless".  […nto your question — here is a seamless answer — enjoy! 😊…]
      required_phrase: Missing required phrase "order".
      max_em_dashes: 2 em dashes; limit is 1.
      max_exclamations: 2 exclamation marks; limit is 0.
      no_emoji: Contains emoji.
      format: Output is not valid JSON (Expecting value: line 1 column 1 (char 0)).
PASS  examples/output_good.json
```

`check` exits 1 if any output fails, so it drops straight into a script or CI job. Save each model response to a file (or pipe it with `-`) and check it.

### Reports

```bash
prompt-slim prompts/ --format markdown --report report.md
prompt-slim prompts/ --format html --report report.html
prompt-slim system_prompt.md --format json
```

## Configuration

Create **.prompt-slim.json** in the current working directory to share settings across a project. Use **--config FILE** to select another file, or **--no-config** to disable configuration.

```json
{
  "max_tokens": 600,
  "min_score": 70,
  "strict": false,
  "ignore": ["PS009"],
  "vague_phrases": ["write like a human", "sois clair"],
  "ritual_phrases": ["imagine you are in a competition"],
  "allowed_phrases": ["as needed"],
  "contradictions": [
    {"first": "use tables", "second": "avoid tables", "label": "tables vs. no tables"}
  ]
}
```

All fields are optional, and custom phrases are matched literally and case-insensitively. **vague_phrases** add PS004 findings, **ritual_phrases** add PS005 findings, and **allowed_phrases** suppress PS004 or PS005 findings for the exact phrases they match. Custom **contradictions** add PS003 checks. The **trim** command also uses custom ritual phrases and allowed phrases.

**.prompt-slim.toml** is supported on Python 3.11 and later with the same keys. Use JSON for compatibility with Python 3.9 and 3.10. Explicit command-line values for **--max-tokens** and **--min-score** override the file, **--strict** enables strict mode, and **--ignore** adds to the configured list. As with the command-line option, hiding findings affects the displayed report but does not change the calculated score.

## Checks

| Code | Severity | What it flags |
|---|---|---|
| PS001 | warning / error | Prompt longer than `--max-tokens` (error above 2x) |
| PS002 | warning | Duplicated or near-duplicated instruction |
| PS003 | error | Contradictory instructions (concise vs. detailed, Markdown vs. plain text, JSON vs. no JSON, lists vs. prose, emojis, clarifying questions, British vs. American spelling, same thing required and forbidden) |
| PS004 | warning | Vague instruction ("follow best practices", "be helpful", "use your best judgment", trailing "etc.") |
| PS005 | info | Ritual or legacy scaffolding ("think step by step", "take a deep breath", "double-check your work", "world-class expert") |
| PS006 | info | ALL-CAPS shouting or "!!" |
| PS007 | info | Negative-only instruction with no alternative given |
| PS008 | info | Threats, bribes or emotional pressure |
| PS009 | info | Enforceable output rule that could move into a check |
| PS010 | warning | Unfilled placeholder (`{{var}}`, `[YOUR NAME]`, `TODO`, `TBD`) |
| PS011 | warning | More than half of the instructions are negative |

Run `prompt-slim --list-codes` to print this list.

Extractable rules: `banned_phrase`, `required_phrase`, `max_words`, `max_chars`, `max_sentences`, `max_em_dashes`, `max_exclamations`, `no_emoji`, and `format` (`json` or `plain_text`).

## Options

| Option | Description |
|---|---|
| `--format text\|json\|markdown\|html` | Report format (default `text`) |
| `--report FILE` | Write the report to a file |
| `--max-tokens N` | Length threshold for PS001 (default 800) |
| `--min-score N` | Exit 1 if any file scores below N |
| `--strict` | Exit 1 on warnings as well as errors |
| `--ignore CODES` | Hide codes, e.g. `PS005,PS007` |
| `--quiet` | Hide info findings in text output |
| `--extract-rules FILE` | Write extracted output rules as JSON |
| `--config FILE` | Load JSON or TOML project configuration |
| `--no-config` | Ignore the default configuration file |
| `--list-codes` | List check codes |
| `--no-color` | Disable ANSI colors |
| `--version` | Print version |

Exit codes: `0` ok, `1` errors found (or warnings with `--strict`, score below `--min-score`, or a failed output check), `2` usage or file error.

### CI example

```yaml
- run: pip install git+https://github.com/camdenbentley/prompt-slim.git
- run: prompt-slim prompts/ --strict --max-tokens 1000
- run: |
    prompt-slim prompts/system.md --extract-rules rules.json
    prompt-slim check --rules rules.json fixtures/outputs/*.txt
```

## Use as a library

```python
from prompt_slim.core import analyze, extract_rules, rules_to_config, check_output, split_units

report = analyze(open("system_prompt.md").read())
print(report.score, [f.code for f in report.findings])

rules = rules_to_config(extract_rules(split_units(open("system_prompt.md").read())))
print(check_output(model_response, rules))
```

## Limitations

- Checks are pattern-based and English-only. They point at likely problems; they don't understand meaning, so review findings before deleting instructions.
- Token counts are estimates, not a real tokenizer.
- Rule extraction only recognizes common phrasings. Add anything it misses to the rules JSON by hand.

## Development

```bash
python3 -m unittest discover -s tests -v
```

## Contributing

Issues and pull requests are welcome. Good additions: more contradiction pairs, non-English phrase lists, a `--suggest` mode that writes a trimmed copy, and SARIF output for code scanning.

## License

MIT © 2026 Camden Bentley. See [LICENSE](LICENSE).
