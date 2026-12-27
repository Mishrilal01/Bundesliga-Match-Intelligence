"""Rate-limited OpenLigaDB ingestion and replayable raw snapshots."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

from dotenv import load_dotenv
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
SEASONS = tuple((league, year) for league in ("bl1", "bl2") for year in range(2010, 2026))
BASE = "https://api.openligadb.de"


def read(path):
    return json.loads(path.read_bytes())


def save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


class Source:
    def __init__(self, raw=RAW):
        self.raw = raw
        self.session = requests.Session()
        contact = os.getenv("OPENLIGADB_CONTACT", "").strip()
        self.session.headers["User-Agent"] = f"BundesligaMatchIntelligence/1.0 {contact}".strip()
        self.next_request = 0.0
        self.pause = max(1.0, float(os.getenv("OPENLIGADB_REQUEST_INTERVAL", "2")))

    def fetch(self, endpoint, path):
        for attempt in range(4):
            time.sleep(max(0, self.next_request - time.monotonic()))
            try:
                response = self.session.get(f"{BASE}/{endpoint}", timeout=30)
                if response.status_code not in (429,) and 400 <= response.status_code < 500:
                    raise RuntimeError(f"{endpoint} returned HTTP {response.status_code}")
                response.raise_for_status()
                result = response.json()
                if path.exists() and path.read_bytes() != response.content:
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
                    archive = self.raw / "revisions" / path.relative_to(self.raw)
                    save(archive.with_name(f"{archive.stem}_{stamp}.json"), path.read_bytes())
                save(path, response.content)
                return result
            except (requests.RequestException, ValueError):
                if attempt == 3:
                    raise
                time.sleep(2 ** (attempt + 1))
            finally:
                self.next_request = time.monotonic() + self.pause


def complete(matches):
    return len(matches) == 306 and all(match.get("matchIsFinished") for match in matches)


def extract(raw=RAW, mode="full", offline=False, seasons=SEASONS):
    """Read cached seasons or selectively fetch changed matchdays for open seasons."""
    source = None if offline else Source(raw)
    bundles = {}
    for league, year in seasons:
        key = f"{league}_{year}"
        matches_file = raw / f"{key}.json"
        table_file = raw / f"table_{key}.json"
        day_dir = raw / "matchdays" / key
        missing = not matches_file.exists()
        if missing and offline:
            raise FileNotFoundError(matches_file)
        matches = (source.fetch(f"getmatchdata/{league}/{year}", matches_file)
                   if missing else read(matches_file))
        groups = defaultdict(list)
        for match in matches:
            groups[match["group"]["groupOrderID"]].append(match)
        for file in day_dir.glob("day_*.json"):
            groups[int(file.stem.split("_")[1])] = read(file)
        effective = [match for day in sorted(groups) for match in groups[day]]
        pending_table = day_dir / "pending_table.flag"
        table_changed = pending_table.exists()
        if source and not missing and mode == "incremental" and not complete(effective):
            for day in range(1, 35):
                marker = day_dir / f"watermark_{day}.json"
                previous = read(marker) if marker.exists() else None
                latest = source.fetch(f"getlastchangedate/{league}/{year}/{day}",
                                      day_dir / f"polled_{day}.json")
                open_day = len(groups[day]) != 9 or any(
                    not match["matchIsFinished"] for match in groups[day]
                )
                fallback = max((match.get("lastUpdateDateTime") or "" for match in groups[day]),
                               default="")
                if open_day or latest != (previous or fallback):
                    refreshed = source.fetch(f"getmatchdata/{league}/{year}/{day}",
                                             day_dir / f"day_{day}.json")
                    if refreshed != groups[day]:
                        save(pending_table, b"pending")
                        table_changed = True
                    groups[day] = refreshed
                save(marker, json.dumps(latest).encode())
            effective = [match for day in sorted(groups) for match in groups[day]]
        if source and (not table_file.exists() or table_changed):
            source.fetch(f"getbltable/{league}/{year}", table_file)
            pending_table.unlink(missing_ok=True)
        official = read(table_file)
        bundles[league, year] = effective, official
        print(f"{key}: {len(effective)} matches, {len(official)} API table rows"
              f"{'' if complete(effective) else ' [INCOMPLETE]'}", flush=True)
    return bundles


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=RAW)
    load_dotenv(ROOT / ".env")
    extract(parser.parse_args().raw)


