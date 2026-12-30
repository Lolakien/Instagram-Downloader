"""Discover links from already visible profile grids, without opening media."""
import json
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from playwright.sync_api import Error

from .profiles import ORIGIN

if TYPE_CHECKING:
    from .access import Session

INTERVAL_MS = 1000
BOTTOM_CHECKS = 3
STALL_CHECKS = 20
OUTPUT = Path("local/scans")


@dataclass
class Scan:
    name: str
    sources: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    scrolls: int = 0
    reels_tab: str = "NOT_SEEN"

    def collect(self, links, tab: str) -> None:
        # A tile retained across frames is not a new occurrence.
        for route, code in links:
            self.sources.setdefault(code, set()).add((tab, route))

    def report(self, status: str) -> dict:
        items = []
        reels = duplicates = 0
        for code, sources in self.sources.items():
            reel = any(tab == "Reels" or route == "reel" for tab, route in sources)
            reels += reel
            duplicates += len(sources) > 1
            route = "reel" if reel else "p"
            items.append({"code": code, "type": "Reel" if reel else "Post",
                          "url": f"{ORIGIN}/{route}/{code}/"})
        return {"profile": self.name, "status": status, "reels_tab": self.reels_tab,
                "scrolls": self.scrolls, "posts": len(items) - reels, "reels": reels,
                "duplicates": duplicates, "total": len(items), "items": items}


def scan_grid(session: "Session", scan: Scan, tab: str, limit: int | None) -> str:
    previous = None
    stable = stalled = loading = 0
    seen = set()
    while True:
        advance = limit is None or scan.scrolls < limit
        status, frame = session.sample(scan.name, tab == "Reels", advance)
        if status == "LOADING":
            # A virtualized grid may briefly remove every tile while loading.
            loading += 1
            if loading >= STALL_CHECKS:
                return "STALLED"
            stable = 0
            session.page.wait_for_timeout(INTERVAL_MS)
            continue
        if status != "GRID_VISIBLE":
            return status
        loading = 0
        if tab == "Posts" and frame["reelsTab"]:
            scan.reels_tab = "PENDING"
        links = frame["links"]
        scan.collect(links, tab)
        before = len(seen)
        seen.update(code for _, code in links)
        position = (frame["top"], frame["bottom"], len(seen))
        if previous is None or len(seen) != before or previous[0] != position[0]:
            print(f"Tab={tab} Scroll={scan.scrolls} Discovered={len(scan.sources)}", flush=True)
        stalled = stalled + 1 if position == previous else 0
        if frame["bottom"] and not frame["busy"] and position == previous:
            stable += 1
            if stable >= BOTTOM_CHECKS:
                return "COMPLETED"
        else:
            stable = 0
        if stalled >= STALL_CHECKS:
            return "STALLED"
        if not frame["bottom"] and not frame["busy"]:
            if not advance:
                return "SCROLL_LIMIT"
            scan.scrolls += 1
        previous = position
        session.page.wait_for_timeout(INTERVAL_MS)


def discover(session: "Session", scan: Scan, limit: int | None) -> str:
    status = scan_grid(session, scan, "Posts", limit)
    if status != "COMPLETED" or scan.reels_tab != "PENDING":
        return status
    if limit is not None and scan.scrolls >= limit:
        return "SCROLL_LIMIT"
    scan.reels_tab = "OPENED"
    status = session.visit(scan.name, reels=True)
    if status == "GRID_VISIBLE":
        status = scan_grid(session, scan, "Reels", limit)
    scan.reels_tab = status
    return status


def scan_profile(session: "Session", name: str, limit: int | None = None) -> str:
    scan = Scan(name)
    print(f"Profile=@{name} Status=SCANNING", flush=True)
    try:
        status = discover(session, scan, limit)
    except Error:
        status = session.stop or ("BROWSER_CLOSED" if session.page.is_closed() else "NETWORK_ERROR")
    except KeyboardInterrupt:
        status = "CANCELLED"

    data = scan.report(status)
    print(f"Scan={status} ReelsTab={scan.reels_tab} Posts={data['posts']} Reels={data['reels']} "
          f"Duplicates={data['duplicates']} Total={data['total']}", flush=True)
    try:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="utf-8", dir=OUTPUT, prefix=f"scan_{name}_",
                               suffix=".json", delete=False) as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        print(f"Report={OUTPUT / Path(file.name).name}")
    except OSError:
        print("SAVE_ERROR. Kiểm tra quyền ghi và dung lượng trong local/scans.")
        if status != "CANCELLED":
            return "SAVE_ERROR"
    if status == "CANCELLED":
        raise KeyboardInterrupt
    return status
