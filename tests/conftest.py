import pathlib
import sys

import pytest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent.parent), str(pathlib.Path(__file__).resolve().parent)]

from callmagpie import cli  # noqa: E402


@pytest.fixture
def run(capsys):
    """Run the command line: run('file', '--json') gives (exit code, stdout, stderr)."""
    def go(*args):
        capsys.readouterr()
        code = cli.main([str(a) for a in args])
        out = capsys.readouterr()
        return code, out.out, out.err
    return go
