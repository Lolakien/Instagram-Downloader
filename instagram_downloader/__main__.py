import argparse
from pathlib import Path

from .profiles import ORIGIN, InputError, profiles


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Instagram Downloader")
    parser.add_argument("urls", nargs="*", metavar="PROFILE_URL")
    parser.add_argument("--input", type=Path, help="File UTF-8, mỗi dòng một URL Profile")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--scan", action="store_true", help="Quét liên kết Posts và Reels")
    mode.add_argument("--resume-reels", type=Path, metavar="REPORT", help="Quét riêng Reels từ báo cáo JSON")
    mode.add_argument("--validate-only", action="store_true", help="Chỉ kiểm tra URL ngoại tuyến")
    mode.add_argument("--download", action="store_true", help="Quét và tải tuần tự toàn bộ Profile")
    parser.add_argument(
        "--from-report", type=Path, metavar="REPORT", help="Dùng báo cáo hoàn tất, bỏ qua quét"
    )
    parser.add_argument("--max-scrolls", type=int, help="Giới hạn số lần cuộn mỗi Profile khi quét")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--quick-test",
        action="store_true",
        help="Thử tải tối đa 3 bài từ màn hình Profile đầu tiên, không cuộn hay tra cứu thêm",
    )
    selection.add_argument(
        "--sample", action="store_true", help="Thử tối đa 3 mục, ưu tiên có cả Post và Reel"
    )
    selection.add_argument("--limit", type=int, metavar="N", help="Chọn N mã bài đầu tiên của mỗi Profile")
    parser.add_argument(
        "--max-lookups", type=int, help="Số lần đọc bổ sung trang bài mỗi Profile (mặc định 0)"
    )
    args = parser.parse_args(argv)
    if args.quick_test and (
        not args.download or args.from_report or args.input or len(args.urls) != 1 or args.max_lookups
    ):
        parser.error("--quick-test cần --download, một URL Profile và Lookups = 0.")
    if args.max_lookups is not None and (not args.download or args.max_lookups < 0):
        parser.error("--max-lookups cần --download và số nguyên không âm.")
    if (args.from_report or args.resume_reels) and (args.urls or args.input):
        parser.error("Khi dùng báo cáo, không nhập thêm URL hoặc --input.")
    if args.max_scrolls is not None and (not (args.scan or args.resume_reels) or args.max_scrolls < 1):
        parser.error("--max-scrolls cần --scan hoặc --resume-reels và số nguyên dương.")
    if not args.download and (args.from_report or args.sample or args.limit is not None):
        parser.error("--from-report, --sample và --limit chỉ dùng với --download.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit cần số nguyên dương.")

    try:
        report = None
        if args.resume_reels or args.from_report:
            from .discovery import load_for_download, load_for_reels

            report = (
                load_for_download(args.from_report) if args.from_report else load_for_reels(args.resume_reels)
            )
            names = [report.name]
        else:
            names = profiles(args.urls, args.input)
        print(f"Profiles={len(names)}")
        if args.validate_only:
            for name in names:
                print(f"{ORIGIN}/{name}/")
            return 0
        from playwright.sync_api import Error

        from .access import run

        if args.download:
            from .download import DownloadOptions
    except InputError as exc:
        parser.error(str(exc))
    except ModuleNotFoundError:
        print("Thiếu thư viện. Chạy python -m pip install -e .")
        return 2
    try:
        if args.download:
            from .direct import DEFAULT_LOOKUPS

            budget = DEFAULT_LOOKUPS if args.max_lookups is None else args.max_lookups
            if report is not None and not budget:
                print(
                    "Báo cáo chỉ lưu mã bài. Lookups=0 chỉ kiểm tra file đã lưu, "
                    "bài còn thiếu sẽ ở trạng thái Pending."
                )
            return run(
                names,
                download=DownloadOptions(
                    report, args.limit, args.sample, lookups=budget, quick=args.quick_test
                ),
            )
        if args.resume_reels:
            return run(names, resume=report, max_scrolls=args.max_scrolls)
        return run(names, scan=args.scan, max_scrolls=args.max_scrolls)
    except Error:
        print("BROWSER_ERROR. Kiểm tra cài đặt bằng python -m playwright install chromium")
        return 2
    except KeyboardInterrupt:
        print("Đã dừng.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
