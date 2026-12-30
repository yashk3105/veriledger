"""The command line: `veriledger check`, `veriledger add` and `veriledger filings`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from .draft import command


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="veriledger", description="Compares the figures of a draft with annual reports (10-K)."
    )
    command.add(parser.add_subparsers(required=True, metavar="command"))
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"veriledger: {error.args[-1] if error.args else type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
