"""Download one post at a time in the current Chromium session."""
import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from playwright.sync_api import Error

from . import storage
from .access import STOP, Session
from .discovery import INTERVAL_MS, Scan, scan_and_report
from .media import Item, MediaError
from .permalink import check_access, open_item

RUNS = Path("local/runs")
HALT = STOP | {"AUTH_UNKNOWN", "UNEXPECTED_PAGE", "RESTRICTED_MEDIA"}


@dataclass(frozen=True)
class DownloadOptions:
    report: Scan | None = None
    limit: int | None = None
    sample: bool = False


def select(scan: Scan, options: DownloadOptions) -> list[Item]:
    items = [Item(i["code"], i["type"] == "Reel") for i in scan.report("COMPLETED")["items"]]
    if options.sample:
        selected = []
        for reel in (False, True):
            first = next((i for i in items if i.reel == reel), None)
            if first:
                selected.append(first)
        return (selected + [i for i in items if i not in selected])[:3]
    return items[:options.limit]


def _one(session: Session, name: str, item: Item) -> int:
    if storage.already_saved(name, item):
        return 0
    session.page.wait_for_timeout(INTERVAL_MS)
    assets = open_item(session, item)

    def check():
        check_access(session, item)

    return storage.save(name, item, assets, check)


def _batch(session: Session, scan: Scan, options: DownloadOptions) -> int:
    items = select(scan, options)
    print(f"Profile=@{scan.name} Discovered={len(scan.sources)} Selected={len(items)}", flush=True)
    results = []
    saved = skipped = errors = files = 0
    stopped = None
    try:
        for index, item in enumerate(items, 1):
            if session.stop or session.page.is_closed():
                stopped = session.stop or "BROWSER_CLOSED"
                break
            count = 0
            try:
                count = _one(session, scan.name, item)
                status = "SAVED" if count else "SKIPPED"
                saved += bool(count)
                skipped += not count
                files += count
            except (MediaError, Error, OSError) as exc:
                if isinstance(exc, MediaError):
                    status = str(exc)
                elif isinstance(exc, OSError):
                    status = "SAVE_ERROR"
                else:
                    status = "BROWSER_CLOSED" if session.page.is_closed() else "NETWORK_ERROR"
                status = session.stop or status
                errors += 1
                if status in HALT:
                    stopped = status
            results.append({"code": item.code, "result": status, "files": count})
            kind = "Reel" if item.reel else "Post"
            print(f"[{index}/{len(items)}] {kind} {status} Files={count}", flush=True)
            if stopped:
                break
    except KeyboardInterrupt:
        stopped = "CANCELLED"

    if stopped:
        print(f"Stopped={stopped} Remaining={len(items) - len(results)}")
    print(f"Selected={len(items)} Saved={saved} Skipped={skipped} Errors={errors} Files={files}", flush=True)
    try:
        RUNS.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="utf-8", dir=RUNS, prefix=f"run_{scan.name}_",
                               suffix=".json", delete=False) as file:
            json.dump({"profile": scan.name, "discovered": len(scan.sources), "selected": len(items),
                       "saved": saved, "skipped": skipped, "errors": errors, "files": files,
                       "stopped": stopped, "results": results}, file, indent=2)
        print(f"DownloadReport={RUNS / Path(file.name).name}")
    except OSError:
        print("SAVE_ERROR. Không ghi được nhật ký trong local/runs.")
        if stopped != "CANCELLED":
            return 2
    if stopped == "CANCELLED":
        raise KeyboardInterrupt
    if stopped:
        return 2
    return 1 if errors else 0


def download_profiles(session: Session, names: list[str], options: DownloadOptions) -> int:
    result = 0
    for name in names:
        scan = options.report
        if scan is None:
            status = session.visit(name)
            print(f"Profile=@{name} Access={status}", flush=True)
            if status == "GRID_VISIBLE":
                scan = Scan(name)
                status = scan_and_report(session, scan)
            if status != "COMPLETED":
                print(f"Download=NOT_STARTED Scan={status}")
                if status in STOP:
                    return 2
                result = 1
                continue
        else:
            print(f"Source=REPORT Restored={len(scan.sources)}", flush=True)
        result = max(result, _batch(session, scan, options))
        if result == 2:
            break
    return result
