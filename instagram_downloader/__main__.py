import argparse
from pathlib import Path

from .profiles import InputError, ORIGIN, profiles


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Instagram Downloader • Phase 1")
    parser.add_argument("urls", nargs="*", metavar="PROFILE_URL")
    parser.add_argument("--input", type=Path, help="File UTF-8, mỗi dòng một URL Profile")
    parser.add_argument("--validate-only", action="store_true", help="Chỉ kiểm tra URL ngoại tuyến")
    args = parser.parse_args(argv)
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
        return run(names)
    except Error:
        print("BROWSER_ERROR. Kiểm tra cài đặt bằng python -m playwright install chromium")
        return 2
    except KeyboardInterrupt:
        print("Đã dừng.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
