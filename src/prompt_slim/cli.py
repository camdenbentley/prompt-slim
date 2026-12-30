"""Command-line interface for prompt-slim."""

from __future__ import annotations

import argparse
import os
import html
import json
import sys
from pathlib import Path

from . import __version__
from .core import CHECKS, Report, Violation, analyze, check_output, rules_to_config

PROMPT_SUFFIXES = {".txt", ".md", ".markdown", ".prompt", ".mdx", ""}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    return Path(path).read_text(encoding="utf-8-sig")


def _collect(paths: list[str]) -> list[str]:
    files: list[str] = []
    for p in paths:
        pp = Path(p)
        if p == "-" or pp.is_file():
            files.append(p)
        elif pp.is_dir():
            for f in sorted(pp.rglob("*")):
                if f.is_file() and f.suffix.lower() in PROMPT_SUFFIXES and not (set(f.parts) & SKIP_DIRS):
                    files.append(str(f))
        else:
            raise FileNotFoundError(p)
    return files


def _color(enabled: bool):
    codes = {"error": "31", "warning": "33", "info": "36", "bold": "1", "dim": "2", "green": "32"}

    def c(text: str, name: str) -> str:
        if not enabled:
            return text
        return f"\033[{codes[name]}m{text}\033[0m"

    return c


def format_text(reports: list[Report], color: bool = False, quiet: bool = False) -> str:
    c = _color(color)
    lines: list[str] = []
    for r in reports:
        lines.append(c(r.path, "bold"))
        for f in r.findings:
            if quiet and f.severity == "info":
                continue
            sev = c(f"{f.severity:<7}", f.severity)
            lines.append(f"  {f.line:>4}  {sev}  {f.code}  {f.message}")
            if f.excerpt:
                lines.append(f"        {c('> ' + f.excerpt, 'dim')}")
            lines.append(f"        {c('hint: ' + f.hint, 'dim')}")
        cnt = r.counts()
        lines.append(
            f"  score {r.score}/100  |  ~{r.est_tokens} tokens, {r.words} words, {r.units} instructions  |  "
            f"{cnt['error']} error(s), {cnt['warning']} warning(s), {cnt['info']} info  |  {len(r.rules)} extractable rule(s)"
        )
        lines.append("")
    if len(reports) > 1:
        avg = round(sum(r.score for r in reports) / len(reports))
        lines.append(f"{len(reports)} files, average score {avg}/100")
    return "\n".join(lines).rstrip() + "\n"


def format_markdown(reports: list[Report]) -> str:
    out = ["# prompt-slim report", ""]
    for r in reports:
        cnt = r.counts()
        out += [f"## {r.path}", "",
                f"Score **{r.score}/100** · ~{r.est_tokens} tokens · {r.units} instructions · "
                f"{cnt['error']} errors, {cnt['warning']} warnings, {cnt['info']} info", ""]
        if r.findings:
            out += ["| Line | Severity | Code | Finding | Hint |", "|---:|---|---|---|---|"]
            for f in r.findings:
                msg = f.message.replace("|", "\\|")
                hint = f.hint.replace("|", "\\|")
                out.append(f"| {f.line} | {f.severity} | {f.code} | {msg} | {hint} |")
            out.append("")
        if r.rules:
            out += ["Extractable rules: " + ", ".join(f"`{x.kind}={json.dumps(x.value)}`" for x in r.rules), ""]
    return "\n".join(out)


def format_html(reports: list[Report]) -> str:
    e = html.escape
    parts = ["<!doctype html><html><head><meta charset='utf-8'><title>prompt-slim report</title>",
             "<style>body{font-family:system-ui,sans-serif;margin:2rem;max-width:1100px}"
             "table{border-collapse:collapse;width:100%;margin-bottom:1.5rem}td,th{border:1px solid #ddd;padding:6px;text-align:left;vertical-align:top}"
             ".error{color:#b00020}.warning{color:#9a6700}.info{color:#0969da}.ex{color:#666;font-size:.9em}</style></head><body>",
             "<h1>prompt-slim report</h1>"]
    for r in reports:
        cnt = r.counts()
        parts.append(f"<h2>{e(r.path)}</h2><p>Score <b>{r.score}/100</b> · ~{r.est_tokens} tokens · {r.units} instructions · "
                     f"{cnt['error']} errors, {cnt['warning']} warnings, {cnt['info']} info</p>")
        if r.findings:
            parts.append("<table><tr><th>Line</th><th>Severity</th><th>Code</th><th>Finding</th><th>Hint</th></tr>")
            for f in r.findings:
                ex = f"<div class='ex'>{e(f.excerpt)}</div>" if f.excerpt else ""
                parts.append(f"<tr><td>{f.line}</td><td class='{f.severity}'>{f.severity}</td><td>{f.code}</td>"
                             f"<td>{e(f.message)}{ex}</td><td>{e(f.hint)}</td></tr>")
            parts.append("</table>")
    parts.append("</body></html>")
    return "\n".join(parts)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="prompt-slim",
        description="Audit LLM prompts / system prompts / CLAUDE.md-style files for bloat, duplicates, "
                    "contradictions and vague rules, and move enforceable rules into deterministic output checks.",
    )
    p.add_argument("paths", nargs="*", help="Prompt files, directories, or '-' for stdin.")
    p.add_argument("--format", choices=["text", "json", "markdown", "html"], default="text", help="Report format (default: text).")
    p.add_argument("--report", metavar="FILE", help="Write the report to FILE instead of stdout.")
    cfg = p.add_mutually_exclusive_group()
    cfg.add_argument("--config", metavar="FILE", help="Load project settings and custom phrases from a JSON or TOML file.")
    cfg.add_argument("--no-config", action="store_true", help="Do not load .prompt-slim.json or .prompt-slim.toml from the current directory.")
    p.add_argument("--max-tokens", type=int, default=None, help="Length threshold for PS001 (default: 800 estimated tokens).")
    p.add_argument("--min-score", type=int, default=None, help="Exit 1 if any file scores below this (0-100).")
    p.add_argument("--strict", action="store_true", help="Exit 1 on warnings as well as errors.")
    p.add_argument("--ignore", default="", metavar="CODES", help="Comma-separated codes to hide, e.g. PS005,PS007.")
    p.add_argument("--quiet", action="store_true", help="Hide info-level findings in text output.")
    p.add_argument("--extract-rules", metavar="FILE", help="Write enforceable rules found in the prompt(s) as JSON.")
    p.add_argument("--list-codes", action="store_true", help="List all check codes and exit.")
    p.add_argument("--no-color", action="store_true", help="Disable ANSI colors.")
    p.add_argument("--version", action="version", version=f"prompt-slim {__version__}")

    return p


def _run_check(args: argparse.Namespace) -> int:
    try:
        cfg = json.loads(Path(args.rules).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"prompt-slim: cannot read rules {args.rules}: {e}", file=sys.stderr)
        return 2
    results = []
    failed = False
    for path in args.outputs:
        try:
            text = _read(path)
        except OSError as e:
            print(f"prompt-slim: cannot read {path}: {e}", file=sys.stderr)
            return 2
        vs: list[Violation] = check_output(text, cfg)
        failed = failed or bool(vs)
        results.append({"path": path, "passed": not vs, "violations": [v.to_dict() for v in vs]})
    if args.format == "json":
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        for r in results:
            status = "PASS" if r["passed"] else "FAIL"
            print(f"{status}  {r['path']}")
            for v in r["violations"]:
                line = f"      {v['rule']}: {v['message']}"
                if v.get("excerpt"):
                    line += f"  [\u2026{v['excerpt'].strip()}\u2026]"
                print(line)
    return 1 if failed else 0


def build_check_parser() -> argparse.ArgumentParser:
    chk = argparse.ArgumentParser(prog="prompt-slim check", description="Check model output file(s) against a rules JSON file.")
    chk.add_argument("--rules", required=True, help="Rules JSON produced by --extract-rules (edit freely).")
    chk.add_argument("outputs", nargs="+", help="Model output files, or '-' for stdin.")
    chk.add_argument("--format", choices=["text", "json"], default="text")
    return chk


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "trim":
        from .trim import run_trim
        return run_trim(argv[1:])
    if argv and argv[0] == "check":
        return _run_check(build_check_parser().parse_args(argv[1:]))
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_codes:
        for code, (sev, desc) in CHECKS.items():
            print(f"{code}  {sev:<7}  {desc}")
        return 0
    if not args.paths:
        parser.print_help()
        return 2
    try:
        files = _collect(args.paths)
    except FileNotFoundError as e:
        print(f"prompt-slim: no such file or directory: {e}", file=sys.stderr)
        return 2
    if not files:
        print("prompt-slim: no prompt files found", file=sys.stderr)
        return 2
    from .config import load_config
    try:
        settings = load_config(args.config, disabled=args.no_config)
    except ValueError as exc:
        print(f"prompt-slim: {exc}", file=sys.stderr)
        return 2
    max_tokens = args.max_tokens if args.max_tokens is not None else settings.max_tokens
    min_score = args.min_score if args.min_score is not None else settings.min_score
    strict = args.strict or settings.strict
    ignore = set(settings.ignore) | {c.strip().upper() for c in args.ignore.split(",") if c.strip()}
    if settings.path:
        for dest in (args.report, args.extract_rules):
            if dest:
                a, b = Path(dest), Path(settings.path)
                if a.resolve() == b.resolve() or (a.exists() and b.exists() and os.path.samefile(a, b)):
                    print(f"prompt-slim: {dest}: refusing to overwrite the configuration file", file=sys.stderr)
                    return 2
    reports: list[Report] = []
    for f in files:
        try:
            text = _read(f)
        except (OSError, UnicodeDecodeError) as e:
            print(f"prompt-slim: cannot read {f}: {e}", file=sys.stderr)
            return 2
        rep = analyze(text, f, max_tokens=max_tokens, config=settings)
        if ignore:
            rep.findings = [x for x in rep.findings if x.code not in ignore]
        reports.append(rep)

    if args.extract_rules:
        all_rules = [r for rep in reports for r in rep.rules]
        cfg = rules_to_config(all_rules, source=", ".join(rep.path for rep in reports))
        Path(args.extract_rules).write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"prompt-slim: wrote {len(all_rules)} extracted rule(s) to {args.extract_rules}", file=sys.stderr)

    if args.format == "json":
        payload = reports[0].to_dict() if len(reports) == 1 else [r.to_dict() for r in reports]
        out = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    elif args.format == "markdown":
        out = format_markdown(reports)
    elif args.format == "html":
        out = format_html(reports)
    else:
        color = (not args.no_color) and sys.stdout.isatty() and not args.report
        out = format_text(reports, color=color, quiet=args.quiet)
    if args.report:
        Path(args.report).write_text(out, encoding="utf-8")
    else:
        sys.stdout.write(out)

    severities = {f.severity for r in reports for f in r.findings}
    if "error" in severities or (strict and "warning" in severities):
        return 1
    if min_score is not None and any(r.score < min_score for r in reports):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
