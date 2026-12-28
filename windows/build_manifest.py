"""Generate the installer inventory only at the end of packaging."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from installer import seal

if __name__ == "__main__":
    print(seal(Path(sys.argv[1]), sys.argv[2]))
