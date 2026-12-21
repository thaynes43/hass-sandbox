"""Isolated power and level interactions for the curated device UI."""

import asyncio

from runtime.tests.room_levels.peer import main

if __name__ == "__main__":
    asyncio.run(main(devices=True))
