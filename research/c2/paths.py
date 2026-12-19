"""Keep generated data separate from the source tree."""

import os
from pathlib import Path

output = Path(os.environ["C2_OUTPUT"])
