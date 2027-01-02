"""Session and transfer work for the desktop client, independent of Qt."""

import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread

from playwright.sync_api import Error

from . import catalog, storage
from .access import SCANNABLE, STOP, Session, browser_session, state
from .direct import DEFAULT_LOOKUPS, collect_grid
from .discovery import Scan, scan_and_report
from .download import DownloadOptions, download_profiles, select
from .history import profile_history
from .media import MediaError


@dataclass(frozen=True)
class Job:
    name: str
    root: Path
    report: Scan | None = None
    scan_only: bool = False
    sample: bool = False
    limit: int | None = None
    resume: bool = False
    lookups: int = DEFAULT_LOOKUPS
    browser_one: bool = False
    quick: bool = False


class Worker(Thread):
    """One visible browser and one job at a time. The GUI exchanges data only."""

    def __init__(self):
        super().__init__(name="instagram-session")
        self.jobs = Queue()
        self.events = Queue()
        self.stopping = Event()  # Log out or application exit only.
        self.cancelled = Event()
        self.blocked = Event()
        self.in_job = False
        self.paused = Event()
        self.reason = None

    def notify(self, kind, *values):
        if kind == "halt":
            self.reason = values[0]
        self.events.put((kind, values))

    def submit(self, job: Job):
        if self.stopping.is_set() or self.blocked.is_set():
            raise RuntimeError("Session unavailable")
        self.cancelled.clear()
        self.paused.clear()
        self.jobs.put(job)

    def stop(self):
        """Cancel the current or queued job without cancelling manual login."""
        self.cancelled.set()
        self.paused.clear()

    def shutdown(self):
        self.stopping.set()
        self.paused.clear()

    def checkpoint(self, *, pause=True):
        if not self.in_job and self.cancelled.is_set():
            # Start may have queued work before the user finished signing in.
            try:
                self.jobs.get_nowait()
            except Empty:
                pass
            else:
                self.cancelled.clear()
                self.notify("done", 1, "CANCELLED")
        if self.in_job and pause and self.paused.is_set():
            self.notify("paused")
            while self.paused.is_set() and not self.stopping.wait(0.1):
                pass
            if not self.cancelled.is_set() and not self.stopping.is_set():
                self.notify("resumed")
        if self.stopping.is_set() or (self.in_job and self.cancelled.is_set()):
            # Share the engine's existing Ctrl+C cleanup and partial reports.
            raise KeyboardInterrupt

    def resume_scan(self, job, history):
        self.notify("restoring")
        scan = history.restore()
        if not scan.sources:
            return None
        pending = {}
        self.known, self.already = len(scan.sources), 0
        expected = catalog.expectations(history.db)
        videos = catalog.video_codes(history.db)
        cap = 1 if job.browser_one else job.limit
        for index, item in enumerate(select(scan, DownloadOptions()), 1):
            if index % 100 == 0:
                self.notify("checking", index, self.known)
            self.checkpoint()
            try:
                if storage.already_saved(
                    job.name,
                    item,
                    job.root,
                    db=history.db,
                    expected=expected.get(item.code, 1),
                    video=item.code in videos,
                ):
                    self.already += 1
                    continue
            except MediaError:
                # A managed, damaged album can be repaired during transfer.
                pass
            pending[item.code] = scan.sources[item.code]
            if cap and not job.sample and len(pending) >= cap:
                break
        self.notify("known", self.known)
        self.notify("restored", self.already)
        return replace(scan, sources=pending)

    def execute(self, session: Session, job: Job) -> int:
        self.reason = None
        self.checkpoint()
        try:
            with profile_history(job.root, job.name, self.checkpoint) as history:
                session.history = history
                return self._execute(session, job)
        except (sqlite3.Error, OSError, ValueError):
            self.notify("halt", "SAVE_ERROR")
            return 1
        finally:
            session.history = None

    def _execute(self, session: Session, job: Job) -> int:
        if job.scan_only:
            session.requests = dict(browser=0, lookups=0, media=0, reused=0)
            with collect_grid(session, job.name):
                status = session.visit(job.name)
                self.notify("access", status)
                if status in SCANNABLE:
                    status = scan_and_report(session, Scan(job.name))
            self.notify("requests", dict(session.requests), 0)
            if status == "COMPLETED":
                return 0
            self.notify("halt", status)
            return 2 if status in STOP else 1
        scan = job.report
        if job.resume:
            scan = self.resume_scan(job, session.history)
            if scan is None:
                self.notify("halt", "NO_HISTORY")
                return 1
            if not scan.sources:
                self.notify("queue", 0, [])
                return 0
        options = DownloadOptions(
            scan,
            job.limit,
            job.sample,
            job.root,
            repair=job.resume,
            lookups=job.lookups,
            browser_one=job.resume and job.browser_one,
            quick=job.quick,
            already=self.already if job.resume else 0,
            known=self.known if job.resume else None,
        )
        return download_profiles(session, [job.name], options)

    def _hold(self, session, reason):
        """Leave Chromium available for inspection, without running more jobs."""
        self.blocked.set()
        self.paused.clear()
        self.notify("blocked", reason)
        while not self.stopping.is_set():
            if session.page.is_closed():
                return "BROWSER_CLOSED"
            try:
                session.page.wait_for_timeout(150)
            except Error:
                # A navigation can interrupt a wait. Never retry the task.
                self.stopping.wait(0.15)
        return "CANCELLED"

    def _serve(self, session: Session) -> str:
        self.checkpoint()
        login = session.visit()
        if login != "SIGNED_IN":
            return self._hold(session, login)
        self.notify("online")
        while not self.stopping.is_set():
            if session.page.is_closed():
                return "BROWSER_CLOSED"
            reason = session.stop or state(session.page.url, {}, "profile")
            if reason in STOP:
                return self._hold(session, reason)
            try:
                job = self.jobs.get_nowait()
            except Empty:
                session.page.wait_for_timeout(120)
                continue
            self.in_job = True
            try:
                code = self.execute(session, job)
            except KeyboardInterrupt:
                if self.stopping.is_set():
                    return "CANCELLED"
                code, self.reason = 1, "CANCELLED"
            except Error:
                code, self.reason = 1, "BROWSER_ERROR"
            except Exception:
                code, self.reason = 1, "WORKER_ERROR"
            finally:
                self.in_job = False
                self.paused.clear()
                self.cancelled.clear()
            if self.stopping.is_set():
                return "CANCELLED"
            reason = session.stop or self.reason
            if reason in {
                "LIMITED",
                "VERIFY",
                "DENIED",
                "SIGNED_OUT",
                "AUTH_UNKNOWN",
                "UNEXPECTED_SITE",
                "UNEXPECTED_PAGE",
                "RESTRICTED_MEDIA",
            }:
                return self._hold(session, reason)
            self.notify("done", code, self.reason)
        return "CANCELLED"

    def run(self):
        status = "BROWSER_ERROR"
        try:
            with browser_session(notify=self.notify, checkpoint=self.checkpoint) as session:
                try:
                    status = self._serve(session)
                except Error:
                    status = self._hold(session, "BROWSER_ERROR")
                except Exception:
                    status = self._hold(session, "WORKER_ERROR")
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
