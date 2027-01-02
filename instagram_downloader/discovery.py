"""Discover links from already visible profile grids, without opening media."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from playwright.sync_api import Error

from .profiles import ORIGIN, InputError, username

if TYPE_CHECKING:
    from .access import Session

INTERVAL_MS = 1000
BOTTOM_CHECKS = 6
STALL_CHECKS = 20
OUTPUT = Path("local/scans")


@dataclass
class Scan:
    name: str
    sources: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    scrolls: int = 0
    reels_tab: str = "NOT_SEEN"
    posts_tab: str = "NOT_STARTED"

    def collect(self, links, tab: str) -> None:
        # A tile retained across frames is not a new occurrence.
        for route, code in links:
            self.sources.setdefault(code, set()).add((tab, route))

    def observe(self, session, links, tab):
        self.collect(links, tab)
        if session.history is not None:
            session.history.add(links, tab)
            if session.grid is not None:
                session.history.remember(session.grid.expected, self.sources)

    def report(self, status: str) -> dict:
        items = []
        reels = duplicates = 0
        for code, sources in self.sources.items():
            reel = any(tab == "Reels" or route == "reel" for tab, route in sources)
            reels += reel
            duplicates += len(sources) > 1
            route = "reel" if reel else "p"
            items.append(
                {
                    "code": code,
                    "type": "Reel" if reel else "Post",
                    "url": f"{ORIGIN}/{route}/{code}/",
                    "sources": [list(source) for source in sorted(sources)],
                }
            )
        return {
            "profile": self.name,
            "status": status,
            "posts_tab": self.posts_tab,
            "reels_tab": self.reels_tab,
            "scrolls": self.scrolls,
            "posts": len(items) - reels,
            "reels": reels,
            "duplicates": duplicates,
            "total": len(items),
            "items": items,
        }


def load_for_reels(path: Path) -> Scan:
    return _load_report(path, completed=False)


def load_for_download(path: Path, *, legacy_only=False) -> Scan:
    return _load_report(path, completed=True, legacy_only=legacy_only)


def _load_report(path: Path, *, completed: bool, legacy_only=False) -> Scan:
    """Use only validated identifiers. Never navigate to a URL from a report."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if legacy_only and isinstance(data, dict) and data.get("profile_history"):
            raise InputError("Already indexed by the desktop application")
        name = data["profile"]
        if not isinstance(name, str) or username(f"{ORIGIN}/{name}/") != name:
            raise ValueError
        allowed = (
            "INCOMPLETE",
            "END_UNCONFIRMED",
            "UNKNOWN",
            "STALLED",
            "SCROLL_LIMIT",
            "NETWORK_ERROR",
            "BROWSER_CLOSED",
            "CANCELLED",
        )
        if completed:
            if data["status"] != "COMPLETED" or data["reels_tab"] not in ("COMPLETED", "NOT_SEEN", "EMPTY"):
                raise InputError("Chỉ tải từ báo cáo đã quét xong Profile (Scan=COMPLETED).")
        elif data["status"] not in allowed or data["reels_tab"] not in (
            "OPENED",
            data["status"],
            "END_UNCONFIRMED",
        ):
            raise InputError("Cần báo cáo đã quét xong Posts và dừng tại tab Reels.")
        if not isinstance(data["items"], list):
            raise ValueError
        posts = "EMPTY" if data.get("posts_tab") == "EMPTY" else "COMPLETED"
        scan = Scan(name, reels_tab=data["reels_tab"], posts_tab=posts)
        for item in data["items"]:
            code = item["code"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code) or code in scan.sources:
                raise ValueError
            sources = item.get("sources")
            if sources is None:
                # v0.2.0 did not record per-tab provenance. A failed tab open
                # with no overlap is recoverable from the canonical item types.
                if data["reels_tab"] != "UNKNOWN" or data["duplicates"] != 0:
                    raise ValueError
                sources = [["Posts", "reel" if item["type"] == "Reel" else "p"]]
            if not isinstance(sources, list) or not sources:
                raise ValueError
            for tab, route in sources:
                if tab not in ("Posts", "Reels") or route not in ("p", "reel"):
                    raise ValueError
                scan.collect([(route, code)], tab)
        summary = scan.report(data["status"])
        counts = ("posts", "reels", "total", "duplicates")
        if not scan.sources or any(type(data[k]) is not int or summary[k] != data[k] for k in counts):
            raise ValueError
        for item, expected in zip(data["items"], summary["items"], strict=True):
            if item["type"] != expected["type"] or item["url"] != expected["url"]:
                raise ValueError
        return scan
    except InputError:
        raise
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise InputError("Báo cáo không hợp lệ hoặc thiếu dữ liệu. Kiểm tra file JSON gốc.") from None


def scan_grid(session: "Session", scan: Scan, tab: str, limit: int | None) -> str:
    """Wait for a quiet bottom. A pending request or failed page is never an end."""
    previous = None
    quiet = idle = 0
    seen = set()
    while True:
        session.checkpoint()
        advance = limit is None or scan.scrolls < limit
        status, frame = session.sample(scan.name, tab == "Reels", advance)
        if status == "EMPTY_WITH_REELS" and tab == "Posts":
            scan.reels_tab = "PENDING"
            if seen or frame.get("data_failed"):
                return "END_UNCONFIRMED"
            if not frame.get("inflight") and not frame.get("busy"):
                return "EMPTY"
            status = "LOADING"
        if status == "LOADING":
            quiet = 0
            idle += 1
            if idle >= STALL_CHECKS:
                return "STALLED"
            session.page.wait_for_timeout(INTERVAL_MS)
            continue
        if status != "GRID_VISIBLE":
            return "END_UNCONFIRMED" if status == "EMPTY" and seen else status
        if tab == "Posts" and frame["reelsTab"]:
            scan.reels_tab = "PENDING"
        links = frame["links"]
        scan.observe(session, links, tab)
        before = len(seen)
        seen.update(code for _, code in links)
        position = (
            frame["top"],
            frame["bottom"],
            frame.get("height"),
            len(seen),
            frame.get("activity"),
            scan.reels_tab,
            tuple(map(tuple, links)),
        )
        moved = previous is None or previous[0] != position[0]
        if moved or len(seen) != before:
            session.notify("scanning", tab, scan.scrolls, len(scan.sources))
            print(f"Tab={tab} Scroll={scan.scrolls} Discovered={len(scan.sources)}", flush=True)
        idle = 0 if moved or len(seen) != before else idle + 1
        settled = (
            frame["bottom"]
            and position == previous
            and not frame["busy"]
            and not frame.get("inflight")
            and not frame.get("has_more")
        )
        quiet = quiet + 1 if settled else 0
        if quiet >= BOTTOM_CHECKS:
            return "END_UNCONFIRMED" if frame.get("data_failed") else "COMPLETED"
        if idle >= STALL_CHECKS:
            return "END_UNCONFIRMED" if frame["bottom"] and not frame["busy"] else "STALLED"
        if not frame["bottom"] and not frame["busy"]:
            if not advance:
                return "SCROLL_LIMIT"
            scan.scrolls += 1
        previous = position
        session.page.wait_for_timeout(INTERVAL_MS)


def discover(session: "Session", scan: Scan, limit: int | None) -> str:
    scan.posts_tab = "OPENED"
    scan.posts_tab = scan_grid(session, scan, "Posts", limit)
    if scan.posts_tab == "END_UNCONFIRMED":
        return "INCOMPLETE"
    if scan.posts_tab not in ("COMPLETED", "EMPTY") or scan.reels_tab != "PENDING":
        return scan.posts_tab
    if limit is not None and scan.scrolls >= limit:
        return "SCROLL_LIMIT"
    return discover_reels(session, scan, limit)


def discover_reels(session: "Session", scan: Scan, limit: int | None) -> str:
    print(f"Tab=Reels Status=OPENING Discovered={len(scan.sources)}", flush=True)
    session.checkpoint()
    session.notify("scanning", "Reels", scan.scrolls, len(scan.sources))
    scan.reels_tab = "OPENED"
    status = session.visit(scan.name, reels=True)
    print(f"Tab=Reels Access={status}", flush=True)
    if status == "GRID_VISIBLE":
        status = scan_grid(session, scan, "Reels", limit)
    scan.reels_tab = status
    if status == "EMPTY" and scan.sources:
        return "COMPLETED"
    return "INCOMPLETE" if status == "END_UNCONFIRMED" else status


def scan_profile(
    session: "Session", name: str, limit: int | None = None, *, resume: Scan | None = None
) -> str:
    return scan_and_report(session, resume or Scan(name), limit, resume_reels=resume is not None)


def scan_and_report(session: "Session", scan: Scan, limit: int | None = None, *, resume_reels=False) -> str:
    name = scan.name
    print(f"Profile=@{name} Status=SCANNING", flush=True)
    try:
        if resume_reels:
            print(f"Resume=Reels Restored={len(scan.sources)}", flush=True)
            status = discover_reels(session, scan, limit)
        else:
            status = discover(session, scan, limit)
    except Error:
        status = session.stop or ("BROWSER_CLOSED" if session.page.is_closed() else "NETWORK_ERROR")
    except KeyboardInterrupt:
        status = "CANCELLED"

    if scan.posts_tab == "OPENED":
        scan.posts_tab = status
    data = scan.report(status)
    if getattr(session, "history", None) is not None:
        data["profile_history"] = True
    print(
        f"Scan={status} PostsTab={scan.posts_tab} ReelsTab={scan.reels_tab} Posts={data['posts']} Reels={data['reels']} "
        f"Duplicates={data['duplicates']} Total={data['total']}",
        flush=True,
    )
    try:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            "w", encoding="utf-8", dir=OUTPUT, prefix=f"scan_{name}_", suffix=".json", delete=False
        ) as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        print(f"Report={OUTPUT / Path(file.name).name}")
        session.notify("scan_report", status, Path(file.name), data)
    except OSError:
        print("SAVE_ERROR. Kiểm tra quyền ghi và dung lượng trong local/scans.")
        if status != "CANCELLED":
            return "SAVE_ERROR"
    if status == "CANCELLED":
        raise KeyboardInterrupt
    return status
