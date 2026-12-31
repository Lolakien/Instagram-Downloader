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
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMenu

    from instagram_downloader.gui import ALL, FULL, LIMIT, REPORT, SAMPLE, SCAN, Window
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
        modes = [w.modes.button(i) for i in (SCAN, FULL, REPORT)]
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
        self.load(self.report)
        w = self.window
        w.receive("result", (0, "SAVED", 2))
        w.receive("active", (1,))
        w.refresh()
        self.assertEqual(w.percent.text(), "33,33%")
        self.assertEqual(w.proxy.index(0, 1).data(), "2 file")
        self.assertEqual(w.proxy.index(0, 2).data(), "100%")
        self.assertTrue(w.table.horizontalHeader().isHidden())
        self.select_tab("ACTIVE")
        self.assertEqual(w.proxy.rowCount(), 1)
        self.assertEqual(w.proxy.index(0, 0).data(), "Reel 2")
        self.assertEqual(w.hint.text(), "Hiển thị 1 bài")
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
        w.last_scan = self.report
        w.modes.button(REPORT).click()
        self.assertEqual(w.report_path, self.report)

    def test_scan_to_full_profile_report(self):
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
        self.assertEqual(w.counters[0].text(), "1.585")
        data = json.loads(self.report.read_text(encoding="utf-8"))
        w.receive("scan_report", ("COMPLETED", self.report, data))
        w.receive("done", (0, None))
        w.refresh()
        self.assertEqual(w.percent.text(), "100%")
        self.assertEqual(w.proxy.rowCount(), 1591)
        self.assertTrue(w.scan_button.isEnabled())
        self.assertTrue(w.start.isVisible())
        self.assertFalse(w.pause.isVisible())
        w.modes.button(REPORT).click()
        deadline = monotonic() + 5
        while w.pending is not None and monotonic() < deadline:
            QTest.qWait(20)
        self.assertEqual(w.folder.text(), "Profile_sample")
        self.assertEqual(w.stats[:2], [1591, 3])
        w.scope.setCurrentIndex(ALL)
        self.assertEqual(w.stats[:2], [1591, 1591])
        self.assertEqual(w.proxy.index(1590, 0).data(), "Reel 1591")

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
        self.assertEqual(w.percent.text(), "100%")
        self.assertEqual([c.text() for c in w.counters.values()], ["1.591", "1", "1", "1"])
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
