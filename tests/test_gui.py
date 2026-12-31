"""Offscreen desktop interactions, including a Phase 2-sized report."""
import json
import os
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from instagram_downloader.discovery import Scan

HAS_QT = find_spec("PySide6") is not None
if HAS_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from instagram_downloader.gui import ALL, LIMIT, REPORT, SAMPLE, SCAN, Window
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
        scan = Scan("sample", reels_tab="COMPLETED")
        scan.collect([("p", f"P{i}") for i in range(1501)], "Posts")
        scan.collect([("reel", f"R{i}") for i in range(90)], "Reels")
        self.report = self.root / "scan_sample.json"
        self.report.write_text(json.dumps(scan.report("COMPLETED")), encoding="utf-8")

    def close_window(self):
        self.window.worker = None
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def load(self, path):
        self.window.modes.button(REPORT).click()
        self.window.read_report(path)
        deadline = monotonic() + 5
        while self.window.pending is not None and monotonic() < deadline:
            QTest.qWait(20)
        self.assertIsNone(self.window.pending)

    def test_url_folder_mode_and_limit(self):
        w = self.window
        self.assertFalse(w.start.isEnabled())
        w.url.setText("https://www.instagram.com/p/abcd/")
        self.assertFalse(w.start.isEnabled())
        w.url.setText("https://www.instagram.com/Some.Name/?g=5")
        self.assertTrue(w.start.isEnabled())
        self.assertEqual(w.hint.text(), "Profile_some.name")
        self.assertEqual(w.scope.currentIndex(), ALL)
        w.scope.setCurrentIndex(LIMIT)
        w.limit.setValue(11)
        self.assertEqual(w.job.limit, 11)
        w.modes.button(SCAN).click()
        self.assertTrue(w.job.scan_only)
        self.assertTrue(w.scan_folder.isVisible())
        self.assertFalse(w.scope.isVisible())
        w.last_scan = self.report
        w.modes.button(REPORT).click()
        self.assertEqual(w.report_path, self.report)

    def test_report_preview_sample_all_and_invalid(self):
        self.load(self.report)
        w = self.window
        self.assertEqual(w.scope.currentIndex(), SAMPLE)
        self.assertTrue(w.start.isEnabled())
        self.assertEqual(w.stats[:2], [1591, 3])
        self.assertEqual(w.results.rows[1][1], "Reel")
        w.scope.setCurrentIndex(ALL)
        self.assertEqual(w.proxy.rowCount(), 1591)
        self.assertEqual(w.stats[:2], [1591, 1591])
        self.load(self.root / "missing.json")
        self.assertFalse(w.start.isEnabled())
        self.assertFalse(w.results.rows)
        self.assertIsNone(w.report)

    def test_progress_and_errors_filtered(self):
        self.load(self.report)
        w = self.window
        w.receive("active", (0,))
        w.receive("result", (0, "SAVED", 5))
        w.receive("result", (1, "SKIPPED", 0))
        w.receive("result", (2, "NO_MEDIA", 0))
        w.refresh()
        self.assertEqual(w.stats, [1591, 3, 1, 1, 1])
        self.assertEqual(w.bar.value(), w.bar.maximum())
        self.assertIn("5 file", w.progress.text())
        w.filter.setCurrentIndex(w.filter.findData("ERROR"))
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
        self.load(self.report)
        w = self.window
        w.scope.setCurrentIndex(ALL)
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
