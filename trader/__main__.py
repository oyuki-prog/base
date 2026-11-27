"""`python -m trader` のエントリポイント。"""
import sys

from trader.cli import main

if __name__ == "__main__":
    sys.exit(main())
