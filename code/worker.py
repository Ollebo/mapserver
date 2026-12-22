"""The background process: scans the maps folder, builds maps, syncs with Ollebo."""
import threading
import time

import config
import processor
import scanner
import store
import sync


def process_loop():
    while True:
        try:
            row = store.claim_job()
            if row:
                processor.process(row)
                continue
        except Exception as e:
            print("worker: {0}".format(e))
        time.sleep(1)


def sync_loop(scanned):
    syncer = sync.Sync()
    while True:
        try:
            syncer.tick(scanned.is_set())
        except Exception as e:
            print("sync: {0}".format(e))
        time.sleep(1)


def main():
    interval = config.int_env("SCAN_INTERVAL", 60)
    concurrency = config.int_env("WORKER_CONCURRENCY", 1)
    store.init()
    store.reset_interrupted()

    scanned = threading.Event()
    threading.Thread(target=sync_loop, args=(scanned,), daemon=True).start()
    for _ in range(concurrency):
        threading.Thread(target=process_loop, daemon=True).start()

    print("worker: scanning {0} every {1}s".format(config.SOURCE_DIR, interval))
    next_scan = 0
    while True:
        if store.pop("request:scan") or time.time() >= next_scan:
            next_scan = time.time() + interval
            try:
                scanner.scan(min_age=min(interval, 10) * 0.8)
                scanned.set()
            except Exception as e:
                print("scan: {0}".format(e))
        time.sleep(1)


if __name__ == "__main__":
    main()
