import time
from fetch_data import fetch_and_save


def run_service(interval_seconds: int = 2700):
    """Run periodic Spotify sync every 45 minutes without swallowing diagnostics."""
    while True:
        try:
            fetch_and_save()
        except Exception as exc:
            print(f"Service loop error: {exc}")
        time.sleep(interval_seconds)


if __name__ == "__main__":
    run_service()
