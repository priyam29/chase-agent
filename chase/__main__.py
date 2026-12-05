import argparse
import json
import sys

from .records import InputError
from .workbook import cross_check
from .workflow import run, settings, summarize


def main():
    parser = argparse.ArgumentParser(description="Reconcile and chase Larkhall’s missing evidence.")
    parser.add_argument("step", choices=["find", "ask", "read", "run", "workbook"])
    parser.add_argument("--client", choices=["larkhall"], default="larkhall")
    parser.add_argument("--period", choices=["26A2", "26A3"], default="26A3")
    parser.add_argument("--baseline", action="store_true", help="Ignore this-week replies for the initial view.")
    args = parser.parse_args()
    if args.step == "workbook":
        root, _, cache = settings()
        folder = root / ("worked-examples/larkhall" if args.period == "26A2" else "clients/larkhall")
        print(json.dumps(cross_check(root, folder, cache), indent=2, ensure_ascii=False))
        return
    try:
        state, outbox = run(*settings(), step=args.step, period=args.period, include_replies=not args.baseline)
    except InputError as exc:
        parser.exit(1, f"Input error: {exc}\n")
    for warning in state["coverage_warnings"]:
        print(f"Incomplete coverage: {warning}", file=sys.stderr)
    for warning in state.get("ingestion_warnings", []):
        print(f"Reply import warning: {warning}", file=sys.stderr)
    n, c, w, m = summarize(state, outbox)
    print(f"{state['period']['vat_period']} · {n} needs you · {c} cleared · {w} waiting on Maya · {m} drafts")


if __name__ == "__main__":
    main()
