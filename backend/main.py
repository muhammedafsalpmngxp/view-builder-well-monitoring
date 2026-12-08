"""Entry point for the command line: python main.py <command> ...   (run from backend/)

    python main.py build "<request>" [--area flaf] [--outputs chart,drilldown] [--no-run]
    python main.py cache build [--area flaf]
    python main.py validate <file.sql>
    python main.py rules sync [--check]
    python main.py doctor
"""
import sys

from app.cli import main

if __name__ == "__main__":
    sys.exit(main())
