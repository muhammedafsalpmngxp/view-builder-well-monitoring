"""python -m app <command> ... is the same as python main.py <command> ..."""
import sys

from app.cli import main

if __name__ == "__main__":
    sys.exit(main())
