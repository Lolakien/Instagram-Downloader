"""Offscreen desktop interactions, including a 1,591-item profile."""

import json
import os
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from instagram_downloader.discovery import Scan
from instagram_downloader.download import DownloadOptions, select

HAS_QT = find_spec("PySide6") is not None
if HAS_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMenu

    from instagram_downloader.gui import ALL, FULL, LIMIT, RESUME, SAMPLE, SCAN, Window
    from instagram_downloader.gui_worker import Worker


@unittest.skipUnless(HAS_QT, "Install the gui extra for desktop tests")
class DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        self.window = Window(settings)
        self.window.root.setText(str(self.root / "downloads"))
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.close_window)
        self.scan = scan = Scan("sample", reels_tab="COMPLETED")
        scan.collect([("p", f"P{i}") for i in range(1501)], "Posts")
        scan.collect([("reel", f"R{i}") for i in range(90)], "Reels")
        self.report = self.root / "scan_sample.json"
        self.report.write_text(json.dumps(scan.report("COMPLETED")), encoding="utf-8")

    def close_window(self):
        self.window.worker = None
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def queue_profile(self, sample=True):
        w = self.window
        w.url.setText("https://www.instagram.com/sample/")
        w.scope.setCurrentIndex(SAMPLE if sample else ALL)
        entries = select(self.scan, DownloadOptions(sample=w.job.sample))
        w.receive("queue", (len(self.scan.sources), entries))
        w.refresh()

    def select_tab(self, status):
        tabs = self.window.filter
        idx = next(i for i in range(tabs.count()) if tabs.tabData(i) == status)
        QTest.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(idx).center())
        self.app.processEvents()
        self.assertEqual(tabs.currentIndex(), idx)

    def test_clean_workspace_never_imports_previous_downloads_or_settings(self):
        from contextlib import chdir

        from instagram_downloader import discovery, download
        from instagram_downloader.gui import new_test_directory
        from instagram_downloader.history import profile_history

        with chdir(self.root):
            previous = Path("downloads") / "Profile_sample"
            previous.mkdir(parents=True)
            (previous / "old.jpg").write_bytes(b"keep")
            discovery.OUTPUT.mkdir(parents=True)
            (discovery.OUTPUT / "scan_sample_old.json").write_bytes(self.report.read_bytes())
            first = new_test_directory()
            with chdir(first), patch("instagram_downloader.gui.QSettings", side_effect=AssertionError):
                window = Window(clean_test=True)
                try:
                    self.assertFalse(window.url.text())
                    self.assertTrue(window.root.isReadOnly())
                    self.assertFalse(window.browse.isEnabled())
                    self.assertEqual(Path(window.root.text()), first / "downloads")
                    self.assertFalse(discovery.OUTPUT.exists())
                    self.assertFalse(download.RUNS.exists())
                    window.url.setText("https://www.instagram.com/sample/")
                    self.assertEqual(window.job.root, first / "downloads")
                    with profile_history(window.job.root, "sample", lambda: None) as history:
                        self.assertFalse(history.restore().sources)
                        history.add([("p", "new")], "Posts")
                finally:
                    window.close()
                    window.deleteLater()
            second = new_test_directory()
            self.assertNotEqual(first, second)
            self.assertEqual(list(second.iterdir()), [])
            self.assertEqual((previous / "old.jpg").read_bytes(), b"keep")
            self.assertTrue((first / "downloads/Profile_sample/history.sqlite3").is_file())

    def test_profile_layout_and_statistics(self):
        w = self.window
        w.resize(745, 880)
        w.url.setText("https://www.instagram.com/sample/")
        self.app.processEvents()

        def position(widget):
            return widget.mapTo(w, widget.rect().center())

        self.assertLess(position(w.login).y(), position(w.url).y())
        self.assertEqual(position(w.url).y(), position(w.paste).y())
        self.assertLess(position(w.url).y(), position(w.root).y())
        self.assertLess(position(w.root).x(), position(w.folder).x())
        self.assertLess(position(w.folder).x(), position(w.scope).x())
        for field in (w.folder, w.browse, w.scope):
            self.assertLessEqual(abs(position(field).y() - position(w.root).y()), 2)
        modes = [w.modes.button(i) for i in (SCAN, FULL, RESUME)]
        self.assertEqual(len(w.modes.buttons()), 3)
        self.assertTrue(modes[1].isChecked())
        self.assertTrue(w.folder.isReadOnly())
        self.assertFalse(w.pause.isVisible())
        x = [position(b).x() for b in [*modes, w.stop, w.start]]
        self.assertEqual(x, sorted(x))
        self.assertLess(position(w.root).y(), position(w.start).y())
        self.assertEqual(len(set(c.parentWidget() for c in w.counters.values())), 4)
        for metric in w.counters.values():
            self.assertLess(position(w.start).y(), position(metric).y())
            self.assertLess(position(metric).y(), position(w.bar).y())
        self.assertLess(position(w.bar).y(), position(w.progress).y())
        self.assertLess(position(w.progress).y(), position(w.filter).y())
        self.assertLess(position(w.filter).y(), position(w.open_folder).y())
        self.assertLess(position(w.open_folder).y(), position(w.run_button).y())

    def test_virtual_rows_and_filtered_actions(self):
        self.queue_profile()
        w = self.window
        w.receive("result", (0, "SAVED", 2))
        w.receive("active", (1,))
        w.refresh()
        self.assertEqual(w.percent.text(), "33.33%")
        self.assertEqual(w.proxy.index(0, 1).data(), "2 files")
        self.assertEqual(w.proxy.index(0, 2).data(), "100%")
        self.assertTrue(w.table.isHeaderHidden())
        self.select_tab("ACTIVE")
        self.assertEqual(w.proxy.rowCount(), 1)
        self.assertEqual(w.proxy.index(0, 0).data(), "Reel 2")
        self.assertEqual(w.hint.text(), "Showing 1 item")
        anchor = w.table.visualRect(w.proxy.index(0, 4)).center()
        QTest.mouseClick(w.table.viewport(), Qt.LeftButton, pos=anchor)
        menu = w.table.findChild(QMenu)
        self.assertIsNotNone(menu)
        try:
            with patch.object(QApplication, "clipboard") as clipboard:
                menu.actions()[1].trigger()
                clipboard.return_value.setText.assert_called_once_with("https://www.instagram.com/reel/R0/")
        finally:
            menu.close()
        w.receive("result", (1, "SAVED", 1))
        w.refresh()
        self.assertEqual(w.proxy.rowCount(), 0)
        self.assertTrue(w.empty.isVisible())
        self.select_tab("SAVED")
        self.assertEqual(w.proxy.rowCount(), 2)

    def test_album_children_progress_and_filtered_menu(self):
        self.queue_profile()
        w = self.window
        w.receive("active", (2,))
        w.receive("album", (("", "", ""),))
        parent = w.proxy.index(2, 0)
        self.assertTrue(w.table.isExpanded(parent))
        self.assertEqual(parent.data(), "Post - P1")
        self.assertEqual(w.proxy.rowCount(parent), 3)
        self.assertEqual(w.proxy.rowCount(), 3)
        self.select_tab("ACTIVE")
        for i, ext in enumerate(("jpg", "mp4", "png")):
            w.receive("file", (i, None))
            parent = w.proxy.index(0, 0)
            self.assertEqual(w.proxy.rowCount(parent), 3)
            self.assertEqual(w.proxy.index(i, 3, parent).data(), "Downloading")
            w.receive("file", (i, f"IG_P1_0{i + 1}.{ext}"))
            self.assertEqual(w.proxy.index(i, 3, parent).data(), "Verified")
            self.assertEqual(w.proxy.index(0, 2).data(), f"{i + 1} / 3")
            self.assertEqual(w.files, 0)
        w.receive("result", (2, "SAVED", 3))
        self.select_tab("SAVED")
        parent = w.proxy.index(0, 0)
        self.assertEqual(w.proxy.rowCount(), 1)
        self.assertTrue(w.table.isExpanded(parent))
        self.assertIn("IG_P1_02.mp4", w.proxy.index(1, 0, parent).data())
        self.assertEqual(w.proxy.index(1, 3, parent).data(), "Completed")
        self.assertEqual((w.files, w.stats[2]), (3, 1))
        with patch.object(w, "show_item") as show:
            w.click_row(w.proxy.index(1, 4, parent))
            menu = w.table.findChild(QMenu)
            try:
                menu.actions()[-1].trigger()
                self.assertEqual(show.call_args.args[1].code, "P1")
                self.assertEqual(show.call_args.args[2], 1)
            finally:
                menu.close()
        w.reset()
        self.assertEqual(w.results.albums, {})

    def test_album_failure_or_stop_never_shows_staged_files_as_saved(self):
        for reason in ("INVALID_IMAGE", "STOPPED"):
            self.queue_profile()
            w = self.window
            w.receive("active", (0,))
            w.receive("album", (("", "", ""),))
            w.receive("file", (0, "IG_P0_01.jpg"))
            w.receive("file", (1, None))
            if reason == "STOPPED":
                w.receive("done", (1, "CANCELLED"))
            else:
                w.receive("result", (0, reason, 0))
                self.select_tab("ERROR")
            parent = w.proxy.index(0, 0)
            self.assertEqual(
                [w.proxy.index(i, 3, parent).data() for i in range(3)],
                ["Not saved", "Stopped" if reason == "STOPPED" else reason, "Not started"],
            )
            self.assertEqual((w.stats[2], w.files), (0, 0))
            w.reset()

    def test_skipped_album_does_not_increment_files(self):
        self.queue_profile()
        w = self.window
        w.receive("active", (0,))
        w.receive("album", (("01.jpg", "02.mp4"),))
        w.receive("result", (0, "SKIPPED", 0))
        self.select_tab("SKIPPED")
        parent = w.proxy.index(0, 0)
        self.assertIn("02.mp4", w.proxy.index(1, 0, parent).data())
        self.assertEqual(w.proxy.index(1, 3, parent).data(), "Skipped")
        self.assertEqual((w.stats[3], w.files), (1, 0))

    def test_url_folder_mode_and_limit(self):
        w = self.window
        self.assertFalse(w.start.isEnabled())
        w.url.setText("https://www.instagram.com/p/abcd/")
        self.assertFalse(w.start.isEnabled())
        w.url.setText("https://www.instagram.com/Some.Name/?g=5")
        self.assertTrue(w.start.isEnabled())
        self.assertEqual(w.folder.text(), "Profile_some.name")
        self.assertEqual(w.scope.currentIndex(), ALL)
        w.scope.setCurrentIndex(LIMIT)
        w.limit.setValue(11)
        self.assertEqual(w.job.limit, 11)
        w.modes.button(SCAN).click()
        self.assertTrue(w.job.scan_only)
        self.assertTrue(w.root.isVisible())
        self.assertFalse(w.scope.isVisible())
        w.modes.button(FULL).click()
        self.assertEqual(w.scope.currentIndex(), ALL)
        self.assertFalse(w.job.scan_only)

    def test_scan_only_then_full_uses_url(self):
        w = self.window
        w.resize(745, 640)
        w.url.setText("https://www.instagram.com/sample/")
        w.modes.button(SCAN).click()
        self.app.processEvents()
        self.assertEqual(w.folder.text(), "@sample")
        self.assertTrue(w.root.isVisible())
        self.assertFalse(w.scope.isVisible())
        w.busy = True
        w.controls()
        w.receive("scanning", ("Posts", 363, 1585))
        w.refresh()
        self.assertEqual(w.bar.maximum(), 0)
        self.assertEqual(w.counters[0].text(), "1,585")
        data = json.loads(self.report.read_text(encoding="utf-8"))
        w.receive("scan_report", ("COMPLETED", self.report, data))
        w.receive("done", (0, None))
        w.refresh()
        self.assertEqual(w.percent.text(), "100%")
        self.assertEqual(w.proxy.rowCount(), 1591)
        self.assertTrue(w.scan_button.isEnabled())
        self.assertTrue(w.start.isVisible())
        self.assertFalse(w.pause.isVisible())
        w.modes.button(FULL).click()
        self.assertEqual(w.folder.text(), "Profile_sample")
        self.assertEqual(w.stats[:2], [0, 0])
        self.assertIsNone(w.job.report)
        self.assertFalse(w.scan_button.isEnabled())
        self.assertTrue(w.url.isVisible())

    def test_resume_uses_profile_and_pending_limit(self):
        w = self.window
        w.url.setText("https://www.instagram.com/sample/")
        w.scope.setCurrentIndex(LIMIT)
        w.limit.setValue(2)
        w.modes.button(RESUME).click()
        self.assertTrue(w.job.resume)
        self.assertEqual(w.job.limit, 2)
        self.assertEqual(w.modes.button(RESUME).text(), "Resume")
        w.receive("restored", (1589,))
        w.receive("queue", (2, select(self.scan, DownloadOptions(limit=2))))
        w.refresh()
        self.assertEqual(w.counters[0].text(), "1,591")
        self.assertEqual(w.counters[3].text(), "0")
        self.assertIn("1,589 already saved", w.hint.text())
        self.assertEqual(w.proxy.rowCount(), 2)
        w.modes.button(FULL).click()
        self.assertFalse(w.job.resume)
        self.assertEqual(w.counters[3].text(), "0")

    def test_only_profile_urls_can_start(self):
        w = self.window
        for mode in (SCAN, FULL, RESUME):
            w.modes.button(mode).click()
            w.url.setText(str(self.report))
            self.assertFalse(w.start.isEnabled())
            w.url.setText("https://www.instagram.com/sample/")
            self.assertTrue(w.start.isEnabled())
            self.assertIsNone(w.job.report)

    def test_progress_and_errors_filtered(self):
        self.queue_profile()
        w = self.window
        w.receive("active", (0,))
        w.receive("result", (0, "SAVED", 5))
        w.receive("result", (1, "SKIPPED", 0))
        w.receive("result", (2, "INVALID_IMAGE", 0))
        w.refresh()
        self.assertEqual(w.stats, [1591, 3, 1, 1, 1])
        self.assertEqual(w.bar.value(), w.bar.maximum())
        self.assertIn("5 file", w.progress.text())
        self.assertEqual(w.percent.text(), "100%")
        self.assertEqual([c.text() for c in w.counters.values()], ["1,591", "1", "1", "1"])
        self.assertIn("3 / 3", w.progress.text())
        self.select_tab("ERROR")
        self.assertEqual(w.proxy.rowCount(), 1)
        self.assertEqual(w.proxy.index(0, 3).data(), "INVALID_IMAGE")

    def test_request_budget_and_deferred_items(self):
        w = self.window
        self.assertEqual(w.lookups.value(), 0)
        self.queue_profile()
        self.assertEqual(w.job.lookups, 0)
        w.receive("result", (0, "DEFERRED", 0))
        w.receive("requests", (dict(browser=4, lookups=0, media=0, reused=0), 1))
        w.refresh()
        self.assertEqual(w.results.rows[0][2], "WAITING")
        self.assertEqual(w.stats[4], 0)
        self.assertIn("Lookups 0", w.hint.text())
        self.assertIn("Pending 1", w.hint.text())
        self.assertIn("Reused 0", w.hint.text())
        w.receive("done", (1, "PENDING_SOURCES"))
        self.assertIn("Pending", w.status.text())
        w.modes.button(SCAN).click()
        self.assertFalse(w.lookups.isVisible())

    def test_quick_test_never_turns_into_manual_browser(self):
        w = self.window
        w.url.setText("https://www.instagram.com/example/")
        w.lookups.setValue(5)
        w.scope.setCurrentIndex(w.scope.findText("Quick test"))
        self.assertTrue(w.job.quick)
        self.assertEqual(w.job.lookups, 0)
        self.assertFalse(w.lookups.isVisible())
        w.modes.button(RESUME).click()
        self.assertFalse(w.job.quick)
        self.assertFalse(w.job.browser_one)
        self.assertEqual(w.scope.findText("Quick test"), -1)

    def test_manual_browser_is_opt_in_only_on_resume(self):
        w = self.window
        w.url.setText("https://www.instagram.com/example/")
        self.assertEqual(w.scope.findText("Browser (1)"), -1)
        w.modes.button(RESUME).click()
        self.assertFalse(w.job.browser_one)
        w.scope.setCurrentIndex(w.scope.findText("Browser (1)"))
        self.assertTrue(w.job.browser_one)
        self.assertFalse(w.lookups.isVisible())
        self.assertEqual(w.start.text(), "Open 1")
        w.modes.button(FULL).click()
        self.assertFalse(w.job.browser_one)
        self.assertEqual(w.scope.findText("Browser (1)"), -1)

    def test_stop_retains_login_and_logout_shuts_down(self):
        w = self.window
        w.url.setText("https://www.instagram.com/sample/")
        with patch.object(Worker, "start"):
            w.start.click()
        thread = w.worker
        w.receive("online", ())
        w.stop.click()
        self.assertTrue(thread.cancelled.is_set())
        self.assertFalse(thread.stopping.is_set())
        w.receive("done", (1, "CANCELLED"))
        self.assertTrue(w.start.isEnabled())
        self.assertTrue(w.online)
        w.login.click()
        self.assertTrue(thread.stopping.is_set())

    def test_controls_and_graceful_close(self):
        w = self.window
        w.url.setText("https://www.instagram.com/sample/")
        with patch.object(Worker, "start") as start:
            w.start.click()
            start.assert_called_once()
        thread = w.worker
        self.assertFalse(w.start.isEnabled())
        self.assertTrue(w.stop.isEnabled())
        self.assertFalse(w.pause.isEnabled())
        self.assertFalse(w.url.isEnabled())
        self.assertEqual(thread.jobs.get_nowait().name, "sample")
        thread.notify("online")
        w.pump()
        self.assertTrue(w.start.isHidden())
        self.assertTrue(w.pause.isVisible())
        w.pause.click()
        self.assertTrue(thread.paused.is_set())
        w.pause.click()
        self.assertFalse(thread.paused.is_set())
        self.assertFalse(w.close())
        self.assertTrue(thread.stopping.is_set())
        thread.notify("closed", "CANCELLED")
        w.pump()
        self.assertFalse(w.isVisible())

    def test_queue_updates_leave_ui_available(self):
        self.queue_profile(sample=False)
        w = self.window
        w.worker = Worker()
        for index in range(1591):
            w.worker.notify("active", index)
            w.worker.notify("result", index, "SKIPPED", 0)
        w.pump()
        self.assertLess(w.stats[3], 1591)
        deadline = monotonic() + 6
        while not w.worker.events.empty() and monotonic() < deadline:
            w.pump()
            self.app.processEvents()
        self.assertEqual(w.stats[3], 1591)
        self.assertEqual(w.bar.value(), w.bar.maximum())

    def test_compact_window_does_not_overlap_controls(self):
        w = self.window
        w.resize(835, 660)
        w.scope.setCurrentIndex(LIMIT)
        self.app.processEvents()
        bottom = w.root.mapTo(w, w.root.rect().bottomLeft()).y()
        self.assertLess(bottom, w.start.mapTo(w, w.start.rect().topLeft()).y())
