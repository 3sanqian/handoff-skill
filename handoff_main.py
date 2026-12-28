"""PyInstaller 打包入口：python -m handoff 的 exe 版。"""
import sys

from handoff.cli import main

if __name__ == "__main__":
    sys.exit(main())
