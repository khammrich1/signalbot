"""PyInstaller entry script (absolute import so the frozen exe works)."""
import sys

from tgbroadcast.app import main

if __name__ == "__main__":
    sys.exit(main())
