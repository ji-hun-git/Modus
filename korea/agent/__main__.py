"""python -m korea.agent replay --persona ... --db ... --out ..."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .replay import ReplayError, run_replay

DEFAULT_DB = "data/generated/korea/agent.sqlite3"
DEFAULT_OUT = "data/generated/korea/runs/latest"
COLS = ("event_id", "type", "event_ref", "decision", "reason_code", "verified", "approval")


def _approval(text: str) -> tuple[str, str]:
    eid, sep, choice = text.partition("=")
    if not sep or not eid or not choice:
        raise argparse.ArgumentTypeError(f"expected eNN=approve|edit|reject, got {text!r}")
    return eid.strip(), choice.strip()


def _table(rows: list[dict]) -> str:
    cells = [list(COLS)] + [[str(r[c]) if c != "verified" else ("yes" if r[c] else "no") for c in COLS] for r in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(COLS))]
    return "\n".join("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in cells)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m korea.agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="replay a persona timeline through the pipeline")
    rp.add_argument("--persona", required=True, type=Path)
    rp.add_argument("--db", type=Path, default=Path(DEFAULT_DB))
    rp.add_argument("--out", type=Path, default=Path(DEFAULT_OUT))
    rp.add_argument("--runner", choices=("template", "deep"), default="template")
    rp.add_argument("--model", default="", help="openai:<model> or ollama:<name> (runner deep)")
    rp.add_argument("--events", default="events.jsonl")
    rp.add_argument("--approve", action="append", type=_approval, default=[], metavar="eNN=CHOICE")
    rp.add_argument("--send-kakao", action="store_true")
    rp.add_argument("--fresh", action="store_true")
    rp.add_argument("--trace", action="store_true", help="send traces to LangSmith (off unless asked)")
    return ap


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        summary = run_replay(args.persona, args.db, args.out, runner=args.runner, model=args.model,
                             events=args.events, approvals=dict(args.approve), send_kakao=args.send_kakao,
                             fresh=args.fresh, trace=args.trace)
    except ReplayError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(_table(summary["rows"]))
    print(f"\ncounts: {summary['counts']}  runner: {summary['runner']}  outbox: {summary['kakao']}  out: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
