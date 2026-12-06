"""Entry point for `python -m wave_assert`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
