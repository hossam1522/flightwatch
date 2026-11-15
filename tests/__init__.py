"""Put ``src/`` on the path and keep the suite's output quiet."""

import logging
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

logging.getLogger("flightwatch").addHandler(logging.NullHandler())
logging.getLogger("flightwatch").propagate = False
