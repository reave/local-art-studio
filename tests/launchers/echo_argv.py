"""Test-only stand-in for comfy.py / tabletop.py: prints sys.argv[1:] as ASCII JSON so a test can compare it.
ECHO_EXIT=<n> exits with n; ECHO_STDERR=<text> writes a stderr line; ECHO_STREAM=1 prints, waits, prints;
ECHO_STREAM_PLAIN=1 does the same with plain print() calls (no flush), the way the real engines write;
ECHO_FRAMES=<n> prints n carriage-return frames ("\\rframe i") and then a newline, on stdout (or on stderr when
ECHO_FRAMES_ERR=1), like a progress bar, followed by "after bar" on stdout."""
import json
import os
import sys
import time

print(json.dumps(sys.argv[1:]), flush=True)
if os.environ.get("ECHO_STDERR"):
    print(os.environ["ECHO_STDERR"], file=sys.stderr, flush=True)
if os.environ.get("ECHO_STREAM"):
    print("tick one", flush=True)
    time.sleep(1.5)
    print("tick two", flush=True)
if os.environ.get("ECHO_STREAM_PLAIN"):
    print("plain one")  # no flush, like comfy.py and tabletop.py: only an unbuffered launcher shows it before the end
    time.sleep(1.5)
    print("plain two")
if os.environ.get("ECHO_FRAMES"):
    stream = sys.stderr if os.environ.get("ECHO_FRAMES_ERR") else sys.stdout
    for i in range(int(os.environ["ECHO_FRAMES"])):
        stream.buffer.write(("\rframe %d" % i).encode("ascii"))
        stream.buffer.flush()
    stream.buffer.write(b"\n")
    stream.buffer.flush()
    print("after bar", flush=True)
sys.exit(int(os.environ.get("ECHO_EXIT", "0")))
