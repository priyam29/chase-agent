import argparse

from .workflow import run, settings, summarize


def main():
    parser = argparse.ArgumentParser(description="Reconcile and chase Larkhall’s missing evidence.")
    parser.add_argument("step", choices=["find", "ask", "read", "run"])
    parser.add_argument("--client", choices=["larkhall"], default="larkhall")
    parser.add_argument("--period", choices=["26A2", "26A3"], default="26A3")
    parser.add_argument("--baseline", action="store_true", help="Ignore this-week replies for the initial view.")
    args = parser.parse_args()
    state, outbox = run(*settings(), step=args.step, period=args.period, include_replies=not args.baseline)
    n, c, w, m = summarize(state, outbox)
    print(f"{state['period']['vat_period']} · {n} needs you · {c} cleared · {w} waiting on Maya · {m} drafts")


if __name__ == "__main__":
    main()
