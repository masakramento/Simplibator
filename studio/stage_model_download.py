"""Bounded parallel reads for reviewed public model files on the Hugging Face CDN."""
import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib import request

from film_core import film_error

CHUNK = 4 * 1024 * 1024


def ranges(out, source, size, expected, http):
    abort = Event()
    deadline = time.monotonic() + 1800
    # Reserve the complete, unpublished destination. Each worker writes exactly its own verified range.
    with out.open("xb") as staging:
        staging.truncate(size)

    def read_range(start):
        end = min(size, start + CHUNK) - 1
        wanted = end - start + 1
        req = request.Request(f"{source}?studioRange={start}", headers={
            "Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"})
        for attempt in range(3):
            if abort.is_set() or time.monotonic() >= deadline:
                raise OSError("The model download was interrupted.")
            try:
                with http().open(req, timeout=35) as response:
                    if response.status != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{size}":
                        raise OSError("The CDN did not honor the requested byte range.")
                    data = response.read(wanted + 1)
                    if len(data) != wanted:
                        raise OSError("Incomplete CDN byte range.")
                with out.open("r+b") as staging:
                    staging.seek(start)
                    staging.write(data)
                return
            except OSError:
                if attempt == 2:
                    abort.set()
                    raise
                abort.wait(.35 * (attempt + 1))

    try:
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="studio-model") as pool:
            for _ in pool.map(read_range, range(0, size, CHUNK)):
                pass
    except OSError:
        raise film_error("The model CDN could not deliver a complete verified range. Retry the installation.",
                         "stage_install", 503) from None
    with out.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise film_error("The downloaded model failed its integrity check.", "stage_install", 422)
