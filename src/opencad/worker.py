"""JSON lines on a private file descriptor, insulated from native library stdout."""

import json
import os
import sys

from .workflow import dispatch, failure


def main():
    with os.fdopen(os.dup(1), "w", encoding="utf-8") as channel, open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 1)

        def send(data):
            channel.write(json.dumps(data, allow_nan=False) + "\n")
            channel.flush()

        try:
            job = json.load(sys.stdin.buffer)

            def progress(i, n, name):
                send({"progress": [i, n, name]})

            send({"result": dispatch(job["action"], job["data"], progress)})
        except Exception as e:
            send({"error": failure(e)})


if __name__ == "__main__":
    main()
