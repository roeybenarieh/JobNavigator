"""List open Comeet jobs in Tel Aviv across a set of company boards.

Usage (from the repo root):
    python -m backend.scripts.comeet_tel_aviv boards.txt

boards.txt holds one board URL per line, e.g. https://www.comeet.com/jobs/acme/76.005
Lines starting with # are ignored."""
import asyncio
import re
import sys

from backend.scraper.ats.comeet import is_comeet, scrape

TEL_AVIV = re.compile(r"tel[\s-]?aviv", re.IGNORECASE)


def _read_boards(path: str) -> list[str]:
    with open(path, encoding="utf-8") as f:
        lines = [line.strip() for line in f]
    return [line for line in lines if line and not line.startswith("#")]


async def main(path: str) -> None:
    for board in _read_boards(path):
        if not is_comeet(board):
            print(f"Skipping non-Comeet URL: {board}")
            continue
        try:
            jobs = await scrape(board)
        except Exception as exc:
            print(f"Error on {board}: {exc}")
            continue
        for job in jobs:
            if any(TEL_AVIV.search(loc or "") for loc in job["locations"]):
                print(f"{job['title']} | {job['location']} | {job['url']}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m backend.scripts.comeet_tel_aviv boards.txt")
    asyncio.run(main(sys.argv[1]))
