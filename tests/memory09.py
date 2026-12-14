"""Exercise the supervisor's RSS stop with an original scaled mmap fixture."""
from pathlib import Path
from tempfile import TemporaryDirectory

from supervisor09 import FLOOR, run_fault


SOURCE = "import mmap\n" + FLOOR + """
    size = 112 * 1024 * 1024
    with mmap.mmap(-1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS) as memory:
        for offset in range(0, size, mmap.PAGESIZE):
            memory[offset] = 1
        time.sleep(60)
"""


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        run_fault(Path(directory), SOURCE, "memory", memory=72 * 1024 * 1024)
    print("PASS scaled anonymous mmap memory stop")
