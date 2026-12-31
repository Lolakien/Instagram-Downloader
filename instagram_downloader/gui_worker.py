"""Session and transfer work for the desktop client, independent of Qt."""
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread

from playwright.sync_api import Error

from .access import STOP, Session, browser_session, state
from .discovery import Scan, scan_and_report
from .download import DownloadOptions, download_profiles
from .media import Item


@dataclass(frozen=True)
class Job:
    name: str
    root: Path
    report: Scan | None = None
    scan_only: bool = False
    sample: bool = False
    limit: int | None = None

    def retry(self, failed: list[Item]) -> "Job":
        """Build a fresh queue exclusively from the current run's failures."""
        if not failed or self.scan_only:
            raise ValueError("No failed downloads to retry")
        scan = Scan(self.name)
        for item in failed:
            scan.collect([("reel" if item.reel else "p", item.code)], "Posts")
        return Job(self.name, self.root, report=scan)


class Worker(Thread):
    """One visible browser and one job at a time. The GUI exchanges data only."""

    def __init__(self):
        super().__init__(name="instagram-session")
        self.jobs = Queue()
        self.events = Queue()
        self.stopping = Event()
        self.paused = Event()
        self.reason = None

    def notify(self, kind, *values):
        if kind == "halt":
            self.reason = values[0]
        self.events.put((kind, values))

    def submit(self, job: Job):
        if self.stopping.is_set():
            raise RuntimeError("Session closing")
        self.paused.clear()
        self.jobs.put(job)

    def stop(self):
        self.stopping.set()
        self.paused.clear()

    def checkpoint(self, *, pause=True):
        if pause and self.paused.is_set():
            self.notify("paused")
            while self.paused.is_set() and not self.stopping.wait(0.1):
                pass
            self.notify("resumed")
        if self.stopping.is_set():
            # Share the engine's existing Ctrl+C cleanup and partial reports.
            raise KeyboardInterrupt

    def execute(self, session: Session, job: Job) -> int:
        self.reason = None
        self.checkpoint()
        if job.scan_only:
            status = session.visit(job.name)
            self.notify("access", status)
            if status == "GRID_VISIBLE":
                status = scan_and_report(session, Scan(job.name))
            if status == "COMPLETED":
                return 0
            self.notify("halt", status)
            return 2 if status in STOP else 1
        try:
            job.root.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.notify("halt", "SAVE_ERROR")
            return 1
        options = DownloadOptions(job.report, job.limit, job.sample, job.root)
        return download_profiles(session, [job.name], options)

    def _serve(self, session: Session) -> str:
        self.checkpoint()
        login = session.visit()
        if login != "SIGNED_IN":
            return login
        self.notify("online")
        while not self.stopping.is_set():
            if session.stop or session.page.is_closed():
                return session.stop or "BROWSER_CLOSED"
            redirected = state(session.page.url, {}, "profile")
            if redirected in STOP:
                return redirected
            try:
                job = self.jobs.get_nowait()
            except Empty:
                # Pump Playwright while idle, including user-initiated close.
                session.page.wait_for_timeout(120)
                continue
            code = self.execute(session, job)
            self.paused.clear()
            if code == 2:
                return self.reason or "SAVE_ERROR"
            self.notify("done", code, self.reason)
        return "CANCELLED"

    def run(self):
        status = "BROWSER_ERROR"
        try:
            with browser_session(notify=self.notify, checkpoint=self.checkpoint) as session:
                status = self._serve(session)
        except KeyboardInterrupt:
            status = "CANCELLED"
        except Error:
            status = "BROWSER_ERROR"
        except OSError:
            status = "SAVE_ERROR"
        except Exception:
            # Do not include browser/page data or temporary URLs in diagnostics.
            status = "WORKER_ERROR"
        finally:
            self.stopping.set()
            self.notify("closed", status)
