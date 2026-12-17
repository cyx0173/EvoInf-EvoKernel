"""`hiker <subcommand> --help` must not print `%%` literally.

argparse always %-formats `help=` (so `%%` is needed there); `description` / `epilog` are only
formatted when they contain `%(prog)`, otherwise printed verbatim -- submit's description used
to say `25%%`, and it printed as `25%%`.
"""

from __future__ import annotations

import argparse

from hiker.cli import main


def _parsers():
    p = main.build_parser()
    yield p
    for a in p._actions:
        if isinstance(a, argparse._SubParsersAction):
            yield from a.choices.values()


def test_help_has_no_literal_double_percent():
    for p in _parsers():
        assert "%%" not in p.format_help(), p.prog
