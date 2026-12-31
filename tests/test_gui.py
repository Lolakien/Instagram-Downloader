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
        self.assertTrue(w.table.horizontalHeader().isHidden())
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
        self.assertTrue(w.scan_folder.isVisible())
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
        self.assertTrue(w.scan_folder.isVisible())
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

    def test_resume_retries_only_current_failures(self):
        w = self.window
        self.assertFalse(w.modes.button(RESUME).isEnabled())
        self.queue_profile(sample=False)
        w.receive("result", (0, "SAVED", 1))
        w.receive("result", (1, "SKIPPED", 0))
        w.receive("result", (2, "NETWORK_ERROR", 0))
        w.receive("result", (1501, "NO_MEDIA", 0))
        w.receive("active", (3,))
        w.receive("closed", ("CANCELLED",))
        w.modes.button(RESUME).click()
        self.assertEqual(w.mode, RESUME)
        self.assertFalse(w.quantity.isVisible())
        self.assertEqual([row[0] for row in w.results.rows], ["P2", "R0"])
        w.worker = Worker()
        w.online = True
        w.start.click()
        job = w.worker.jobs.get_nowait()
        items = select(job.report, DownloadOptions())
        self.assertEqual([(i.code, i.reel) for i in items], [("P2", False), ("R0", True)])
        w.receive("queue", (2, items))
        w.receive("result", (0, "SAVED", 1))
        w.receive("result", (1, "NETWORK_ERROR", 0))
        w.receive("done", (1, None))
        w.start.click()
        again = w.worker.jobs.get_nowait()
        self.assertEqual(list(again.report.sources), ["R0"])
        w.receive("queue", (1, items[1:]))
        w.receive("result", (0, "SKIPPED", 0))
        w.receive("done", (0, None))
        self.assertFalse(w.start.isEnabled())
        self.assertFalse(w.modes.button(RESUME).isEnabled())

    def test_resume_cleared_on_new_run_profile_or_folder(self):
        w = self.window
        for change in ("folder", "profile", "start"):
            self.queue_profile()
            w.receive("result", (0, "NO_MEDIA", 0))
            w.receive("done", (1, None))
            self.assertTrue(w.modes.button(RESUME).isEnabled())
            if change == "folder":
                w.root.setText(str(self.root / "other"))
            elif change == "profile":
                w.url.setText("https://www.instagram.com/other/")
            else:
                with patch.object(Worker, "start"):
                    w.start.click()
            self.assertFalse(w.failed)
            self.assertFalse(w.modes.button(RESUME).isEnabled())

    def test_only_profile_urls_can_start(self):
        w = self.window
        for mode in (SCAN, FULL):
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
        w.receive("result", (2, "NO_MEDIA", 0))
        w.refresh()
        self.assertEqual(w.stats, [1591, 3, 1, 1, 1])
        self.assertEqual(w.bar.value(), w.bar.maximum())
        self.assertIn("5 file", w.progress.text())
        self.assertEqual(w.percent.text(), "100%")
        self.assertEqual([c.text() for c in w.counters.values()], ["1,591", "1", "1", "1"])
        self.assertIn("3 / 3", w.progress.text())
        self.select_tab("ERROR")
        self.assertEqual(w.proxy.rowCount(), 1)
        self.assertEqual(w.proxy.index(0, 3).data(), "NO_MEDIA")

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
