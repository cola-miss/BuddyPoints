"""BuddyPoints 入口。"""
from __future__ import annotations

import sys

from buddypoints.app import main
from buddypoints.buddy import worker_main

if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker_main()
    else:
        main(start_minimized="--minimized" in sys.argv)
