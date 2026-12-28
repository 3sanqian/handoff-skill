"""图形界面 exe 的入口（PyInstaller --windowed）。"""
import sys

from handoff.gui import run

if __name__ == "__main__":
    argv = sys.argv[1:]
    selftest = "--selftest" in argv
    rest = [a for a in argv if a != "--selftest"]
    sys.exit(run(selftest=selftest, initial_dir=rest[0] if rest else None))
