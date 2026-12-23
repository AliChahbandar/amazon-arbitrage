"""Command-line hints."""
import os

from arb import cli


def test_hints_name_the_launcher_for_this_computer():
    assert cli.run_hint("serve", windows=True) == "run.cmd serve"        # PowerShell / cmd cannot run ./run
    assert cli.run_hint("serve", windows=False) == "./run serve"
    assert cli.run_hint("fees-check") == ("run.cmd fees-check" if os.name == "nt" else "./run fees-check")
