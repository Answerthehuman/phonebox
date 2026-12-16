#!/usr/bin/env python3
"""
PhoneBox's own lyrics server: an LRCLIB-compatible API on http://127.0.0.1:8766 backed by your lyrics library, plus the phone's road
through the agent (see tools/lyrics/server.py). Normally started by the phone (the "pb-lyrics-relay" shortcut runs it); it stays up.

    python tools/lyrics-server.py              # library first, lrclib.net for what is missing (and kept)
    python tools/lyrics-server.py --offline    # never ask lrclib.net, the library only
    python tools/lyrics-server.py --lan        # also answer other devices on this network (reading only)
    python tools/lyrics-server.py --idle-exit 1200   # stop after 20 minutes without a phone request

Standard library only (Python 3.8+).
"""
import argparse, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lyrics.server import PORT, serve  # noqa: E402
from lyrics.store import Library  # noqa: E402

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='PhoneBox lyrics server')
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--db', help='library file (default: next to PhoneBox\'s data)')
    ap.add_argument('--offline', action='store_true', help='never ask lrclib.net')
    ap.add_argument('--lan', action='store_true', help='listen on all network interfaces (saving stays local)')
    ap.add_argument('--no-relay', action='store_true', help='do not answer the phone through the agent')
    ap.add_argument('--idle-exit', type=int, default=0, metavar='SECONDS')
    a = ap.parse_args()
    sys.exit(serve(Library(a.db), a.port, a.lan, a.offline, not a.no_relay, a.idle_exit))
