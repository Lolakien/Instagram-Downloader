"""Download one post at a time in the current Chromium session."""

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from playwright.sync_api import Error

from . import catalog, permalink, storage
from .access import SCANNABLE, STOP, Session
from .direct import DEFAULT_LOOKUPS, Grid, check_access, collect_grid, open_item
from .discovery import INTERVAL_MS, Scan, scan_and_report
from .media import Item, MediaError

RUNS = Path("local/runs")
HALT = STOP | {"AUTH_UNKNOWN", "UNEXPECTED_PAGE", "RESTRICTED_MEDIA"}
MISSING_SOURCE = {
    "CAROUSEL_COUNT_UNKNOWN",
    "IMAGE_PREVIEW_ONLY",
    "DEFERRED",
    "NO_MEDIA",
    "NO_VIDEO_SOURCE",
    "INCOMPLETE_CAROUSEL",
}


@dataclass(frozen=True)
class DownloadOptions:
    report: Scan | None = None
    limit: int | None = None
    sample: bool = False
    root: Path | None = None
    repair: bool = False
    lookups: int = DEFAULT_LOOKUPS
    browser_one: bool = False
    quick: bool = False
    already: int = 0
    known: int | None = None


def select(scan: Scan, options: DownloadOptions) -> list[Item]:
    items = [Item(i["code"], i["type"] == "Reel") for i in scan.report("COMPLETED")["items"]]
    if options.sample:
        selected = []
        for reel in (False, True):
            first = next((i for i in items if i.reel == reel), None)
            if first:
                selected.append(first)
        return (selected + [i for i in items if i not in selected])[:3]
    return items[: options.limit]


def _one(
    session: Session, name: str, item: Item, root: Path | None, *, repair=False, browser_one=False
) -> int:
    grid = session.grid
    if item.code in grid.restricted:
        raise MediaError("RESTRICTED_MEDIA")
    expected = grid.expected.get(item.code, 1)
    try:
        if storage.already_saved(
            name,
            item,
            root,
            expected=expected,
            video=item.code in grid.videos,
            on_album=lambda names: session.notify("album", names),
        ):
            return 0
    except MediaError as exc:
        # More confirmed slides than before: replace only with a complete set.
        if str(exc) in {"INCOMPLETE_CAROUSEL", "VIDEO_REQUIRED"}:
            repair = True
        if not repair or not storage.repairable(name, item, root):
            raise
    if not browser_one and session.requests["lookups"] >= session.lookup_limit and not session.grid.get(item):
        raise MediaError("DEFERRED")
    session.page.wait_for_timeout(INTERVAL_MS)
    session.checkpoint()
    known_video = item.code in grid.videos
    try:
        if browser_one:
            check_access(session, item)
            assets = permalink.open_item(session, item)
        else:
            assets = open_item(session, item)
    finally:
        # A partial permalink can be the only evidence that this is an album.
        count = grid.expected.get(item.code, 1)
        new_video = not known_video and item.code in grid.videos
        if count > expected or new_video:
            with catalog.database(storage.profile_dir(name, root), write=True) as db:
                if count > expected:
                    catalog.remember(db, [(item.code, count)])
                if new_video:
                    catalog.remember_videos(db, [item.code])

    if len(assets) < count:
        raise MediaError("INCOMPLETE_CAROUSEL")
    if (item.reel or item.code in grid.videos) and len(assets) == 1 and not assets[0].video:
        raise MediaError("NO_VIDEO_SOURCE")

    def check():
        session.checkpoint()
        (permalink.check_access if browser_one else check_access)(session, item)

    def count_request():
        session.requests["media"] += 1

    def file_progress(index, filename):
        session.notify("file", index, filename)

    if len(assets) > 1:
        session.notify("album", ("",) * len(assets))
    return storage.save(
        name,
        item,
        assets,
        check,
        root=root,
        repair=repair,
        poll=lambda: session.checkpoint(pause=False),
        on_request=count_request,
        on_file=file_progress if len(assets) > 1 else None,
    )


def _initial_grid(session: Session, scan: Scan) -> str:
    """Observe the initial profile only. Never scroll, visit Reels or mark a scan complete."""
    for attempt in range(3):
        session.checkpoint()
        if attempt:
            session.page.wait_for_timeout(INTERVAL_MS)
        status, frame = session.sample(scan.name, False, False)
        if status == "LOADING":
            continue
        if status != "GRID_VISIBLE":
            return status
        scan.collect(frame["links"], "Posts")
    if not scan.sources:
        return "UNKNOWN"
    session.notify("scanning", "Posts", 0, len(scan.sources))
    return "SAMPLED"


def _prepare_queue(session: Session, scan: Scan, options: DownloadOptions):
    items = select(scan, options)
    grid = session.grid
    base = storage.profile_dir(scan.name, options.root)
    storage.recover_publications(base)
    observed = [(code, count) for code, count in grid.expected.items() if code in scan.sources]
    videos = grid.videos.intersection(scan.sources) | {i.code for i in items if i.reel}
    with catalog.database(base, write=bool(observed or videos)) as db:
        if videos:
            catalog.remember_videos(db, videos)
        grid.videos.update(catalog.video_codes(db))
        if observed:
            catalog.remember(db, observed)
        for code, count in catalog.expectations(db).items():
            grid.expected[code] = max(count, grid.expected.get(code, 1))
    sources = grid.summary(items)
    print(f"GridSources={sources}", flush=True)
    if options.quick:
        # Never let the first three unresolved tiles hide a usable source.
        ready = []
        for item in items:
            if item.code in grid.restricted:
                ready = [item]
                break
            if grid.get(item):
                try:
                    if storage.already_saved(
                        scan.name,
                        item,
                        options.root,
                        expected=grid.expected.get(item.code, 1),
                        video=item.code in grid.videos,
                    ):
                        continue
                except MediaError:
                    pass
                ready.append(item)
                if len(ready) == 3:
                    break
        items = (ready or items)[:3]
        if items:
            with catalog.database(base, write=True) as db:
                catalog.add_items(db, [(i.code, int(i.reel)) for i in items])
    if options.browser_one:
        items = items[:1]
    if not options.browser_one:
        items, risk = grid.schedule(items, INTERVAL_MS)
        sources["at_risk"] = risk
        session.notify("sources", sources["ready"], sources["expired"], risk)
    return items, sources


def _batch(session: Session, scan: Scan, options: DownloadOptions) -> int:
    items, sources = _prepare_queue(session, scan, options)
    print(f"Profile=@{scan.name} Discovered={len(scan.sources)} Selected={len(items)}", flush=True)
    session.notify("queue", len(scan.sources), items)
    results = []
    saved = skipped = errors = files = deferred = misses = lookup_misses = 0
    lookups_paused = False
    stopped = None
    try:
        for index, item in enumerate(items, 1):
            session.checkpoint()
            if session.stop or session.page.is_closed():
                stopped = session.stop or "BROWSER_CLOSED"
                break
            count = 0
            reason = None
            prior_lookups = session.requests["lookups"]
            try:
                session.notify("active", index - 1)
                count = _one(
                    session,
                    scan.name,
                    item,
                    options.root,
                    repair=options.repair,
                    browser_one=options.browser_one,
                )
                status = "SAVED" if count else "SKIPPED"
                misses = 0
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
                if status in MISSING_SOURCE:
                    reason = session.grid.missing_reason(item) if status == "DEFERRED" else status
                    status = "DEFERRED"
                    deferred += 1
                    misses = 0
                else:
                    errors += 1
                    misses += 1
                if status in HALT:
                    stopped = status
                elif misses >= 3:
                    stopped = "REPEATED_FAILURES"
            # Keep processing known sources, but never keep requesting pages
            # after three consecutive opt-in lookups returned no usable media.
            if session.requests["lookups"] > prior_lookups:
                lookup_misses = lookup_misses + 1 if reason else 0
                if lookup_misses >= 3:
                    session.lookup_limit = session.requests["lookups"]
                    lookups_paused = True
                    print("Lookups=PAUSED Reason=REPEATED_MISSING_SOURCE", flush=True)
            session.notify("result", index - 1, status, count)
            if status not in ("SKIPPED", "DEFERRED"):
                session.notify("requests", dict(session.requests), deferred)
            row = {"code": item.code, "result": status, "files": count}
            if reason:
                row["reason"] = reason
            results.append(row)
            kind = "Reel" if item.reel else "Post"
            detail = f" Reason={reason}" if reason else ""
            print(f"[{index}/{len(items)}] {kind} {status} Files={count}{detail}", flush=True)
            if stopped:
                break
    except KeyboardInterrupt:
        stopped = "CANCELLED"

    session.notify("requests", dict(session.requests), deferred)
    unprocessed = [i.code for i in items[len(results) :]]
    reasons = dict(Counter(row["reason"] for row in results if "reason" in row))
    session.notify("remaining", len(unprocessed), deferred, reasons)
    if reasons:
        print(f"DeferredReasons={reasons}", flush=True)
    print(f"Requests={session.requests} Deferred={deferred}", flush=True)
    print(f"AlreadySaved={options.already} Unprocessed={len(unprocessed)}", flush=True)
    if stopped:
        session.notify("halt", stopped)
        print(f"Stopped={stopped} Remaining={len(items) - len(results) + deferred}")
    print(f"Selected={len(items)} Saved={saved} Skipped={skipped} Errors={errors} Files={files}", flush=True)
    try:
        RUNS.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            "w", encoding="utf-8", dir=RUNS, prefix=f"run_{scan.name}_", suffix=".json", delete=False
        ) as file:
            json.dump(
                {
                    "profile": scan.name,
                    "discovered": len(scan.sources),
                    "selected": len(items),
                    "already_saved": options.already,
                    "known": options.known,
                    "unprocessed": len(unprocessed),
                    "unprocessed_codes": unprocessed,
                    "saved": saved,
                    "skipped": skipped,
                    "errors": errors,
                    "files": files,
                    "stopped": stopped,
                    "deferred": deferred,
                    "requests": dict(session.requests),
                    "grid_sources": sources,
                    "deferred_reasons": reasons,
                    "quick": options.quick,
                    "lookups_paused": lookups_paused,
                    "results": results,
                },
                file,
                indent=2,
            )
        session.notify("run_report", Path(file.name))
        print(f"DownloadReport={RUNS / Path(file.name).name}")
    except OSError:
        print("SAVE_ERROR. Không ghi được nhật ký trong local/runs.")
        if stopped != "CANCELLED":
            return 2
    if stopped == "CANCELLED":
        raise KeyboardInterrupt
    if stopped:
        return 2
    if deferred:
        if deferred == len(items) and not session.requests["media"]:
            print("Download=NOT_STARTED Reason=NO_USABLE_SOURCE", flush=True)
            session.notify("halt", "NO_USABLE_SOURCE")
        else:
            session.notify("halt", "LOOKUPS_PAUSED" if lookups_paused else "PENDING_SOURCES")
    return 1 if errors or deferred else 0


def download_profiles(session: Session, names: list[str], options: DownloadOptions) -> int:
    if options.quick and (
        options.report
        or options.browser_one
        or options.lookups
        or options.sample
        or options.limit is not None
        or len(names) != 1
    ):
        raise ValueError("Quick test requires a single profile and no extra requests")
    result = 0
    for name in names:
        session.requests = dict(browser=0, lookups=0, media=0, reused=0)
        session.lookup_limit = options.lookups
        session.checking_profile = True
        scan = options.report
        if scan is None:
            with collect_grid(session, name):
                status = session.visit(name)
                session.notify("access", status)
                print(f"Profile=@{name} Access={status}", flush=True)
                if status in SCANNABLE and (not options.quick or status == "GRID_VISIBLE"):
                    scan = Scan(name)
                    status = _initial_grid(session, scan) if options.quick else scan_and_report(session, scan)
            if status != ("SAMPLED" if options.quick else "COMPLETED"):
                session.notify("halt", status)
                print(f"Download=NOT_STARTED Scan={status}")
                if status in STOP:
                    return 2
                result = 1
                continue
        else:
            if not isinstance(session.grid, Grid) or session.grid.name != name:
                session.grid = Grid(name)
            print(f"Source=REPORT Restored={len(scan.sources)}", flush=True)
        try:
            result = max(result, _batch(session, scan, options))
        except (MediaError, OSError) as exc:
            session.notify("halt", str(exc) if isinstance(exc, MediaError) else "SAVE_ERROR")
            print("Cannot read or update profile history.", flush=True)
            return 2
        if result == 2:
            break
    return result
