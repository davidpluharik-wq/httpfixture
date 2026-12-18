"""Allow running the package with ``python -m httpfixture``."""

from __future__ import annotations

import sys

from httpfixture.cli import main

if __name__ == "__main__":
    sys.exit(main())
