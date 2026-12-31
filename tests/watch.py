"""Watch only the isolated synthetic smoke test on the hosted CI machine."""

from contextlib import contextmanager
import faulthandler
import os
import threading
import time


@contextmanager
def progress(root):
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("TF_WATCH_SMOKE") != "1":
        yield
        return
    start = time.monotonic()
    stop = threading.Event()

    def watch():
        previous = None
        while not stop.wait(15):
            # Never inspect or log the contents or names of media. Look for
            # growing encodes and completed cache entries inside this fixture.
            try:
                sizes = [p.stat().st_size for p in root.rglob("*") if p.is_file()]
            except OSError:
                continue  # an encoder renamed a temporary file during the scan
            marker = (len(sizes), sum(sizes))
            print(f"Synthetic edit {time.monotonic()-start:.0f}s | {marker[0]} files, "
                  f"{marker[1]//1024} KiB", flush=True)
            if marker != previous:
                faulthandler.dump_traceback_later(180, exit=True)
                previous = marker

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        faulthandler.cancel_dump_traceback_later()
