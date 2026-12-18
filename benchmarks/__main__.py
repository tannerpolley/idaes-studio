from argparse import ArgumentParser
from pathlib import Path

from .contracts import CASE_IDS, ENGINES
from .report import write_report
from .runner import run


def main():
    parser = ArgumentParser()
    command = parser.add_subparsers(required=True).add_parser("run")
    command.add_argument("--case", choices=["all", *CASE_IDS], default="all")
    command.add_argument("--engine", choices=["all", *ENGINES], default="all")
    command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(
        args.out,
        CASE_IDS if args.case == "all" else [args.case],
        ENGINES if args.engine == "all" else [args.engine],
    )
    write_report(result, args.out)
    return int(
        any(
            c.status in ("failed", "timed_out") or False in c.checks.values()
            for c in result.cells
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
