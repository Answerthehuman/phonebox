#!/usr/bin/env python3
"""
PhoneBox's own lyrics server: an LRCLIB-compatible API on http://127.0.0.1:8766 backed by your lyrics library, plus the phone's road
through the agent (see tools/lyrics/server.py). Normally started by the phone (the "pb-lyrics-relay" shortcut runs it); it stays up.

    python tools/lyrics-server.py              # library first, lrclib.net for what is missing (and kept)
    python tools/lyrics-server.py --offline    # never ask lrclib.net, the library only
    python tools/lyrics-server.py --lan        # also answer other devices on this network (reading only)
    python tools/lyrics-server.py --idle-exit 1200   # stop after 20 minutes without a phone request
    python tools/lyrics-server.py --check      # port 8766 does not answer? this says why

While it runs it also fetches lyrics ahead of time: the songs in Spotify's queue (through PhoneBox's own Spotify connection), and,
after "lyrics-library.py spotify-login", the playlist that is playing and the playlists you chose with "lyrics-library.py choose".
It writes what it does to server.log next to the library.

Standard library only (Python 3.8+).
"""
import argparse, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lyrics.server import PORT, check, serve  # noqa: E402
from lyrics.store import Library  # noqa: E402

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='PhoneBox lyrics server')
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--db', help='library file (default: next to PhoneBox\'s data)')
    ap.add_argument('--offline', action='store_true', help='never ask lrclib.net')
    ap.add_argument('--lan', action='store_true', help='listen on all network interfaces (saving stays local)')
    ap.add_argument('--no-relay', action='store_true', help='do not answer the phone through the agent')
    ap.add_argument('--idle-exit', type=int, default=0, metavar='SECONDS')
    ap.add_argument('--no-prefetch', action='store_true', help='do not fetch lyrics ahead of time')
    ap.add_argument('--check', action='store_true', help='find out why the server does not answer, then exit')
    a = ap.parse_args()
    if a.check:
        sys.exit(check(a.port))
    sys.exit(serve(Library(a.db) if a.db else None, a.port, a.lan, a.offline, not a.no_relay, a.idle_exit, prefetch=not a.no_prefetch))
