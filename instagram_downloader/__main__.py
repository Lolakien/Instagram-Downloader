import argparse
from pathlib import Path

from .profiles import InputError, ORIGIN, profiles


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Instagram Downloader • Phase 2")
    parser.add_argument("urls", nargs="*", metavar="PROFILE_URL")
    parser.add_argument("--input", type=Path, help="File UTF-8, mỗi dòng một URL Profile")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--scan", action="store_true", help="Quét liên kết Posts và Reels")
    mode.add_argument("--validate-only", action="store_true", help="Chỉ kiểm tra URL ngoại tuyến")
    parser.add_argument("--max-scrolls", type=int, help="Giới hạn số lần cuộn mỗi Profile khi quét")
    args = parser.parse_args(argv)
    if args.max_scrolls is not None and (not args.scan or args.max_scrolls < 1):
        parser.error("--max-scrolls cần --scan và số nguyên dương.")
    try:
        names = profiles(args.urls, args.input)
    except InputError as exc:
        parser.error(str(exc))
    print(f"Profiles={len(names)}")
    if args.validate_only:
        for name in names:
            print(f"{ORIGIN}/{name}/")
        return 0
    try:
        from playwright.sync_api import Error
        from .access import run
    except ModuleNotFoundError:
        print("Thiếu thư viện. Chạy python -m pip install -e .")
        return 2
    try:
        return run(names, scan=args.scan, max_scrolls=args.max_scrolls)
    except Error:
        print("BROWSER_ERROR. Kiểm tra cài đặt bằng python -m playwright install chromium")
        return 2
    except KeyboardInterrupt:
        print("Đã dừng.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
