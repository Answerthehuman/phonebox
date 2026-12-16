"""
The PhoneBox lyrics server: runs on the computer next to the agent (which is on port 8765) and answers on two roads.

1. HTTP on 127.0.0.1:8766, LRCLIB-compatible, so anything that speaks to lrclib.net can use it by changing the base URL:
       GET  /api/get?track_name=&artist_name=&album_name=&duration=     one record, or 404
       GET  /api/get/{id}
       GET  /api/search?q=&track_name=&artist_name=&album_name=         a list
       GET  /api/library/stats
       POST /api/library/save      (this computer only) a record you synced: {trackName, artistName, albumName, duration, syncedLyrics}
   CORS is open (*), as on LRCLIB. --lan also listens on the local network; saving stays limited to this computer.

2. Through the agent's webhook store, for the phone (the phone app can only talk to the agent): the phone leaves a request under
   "lyrics-req" and reads the answer from "lyrics-res-<id>". This is the same protocol as the old tools/lyrics-relay.py, so older
   panels keep working, plus a "save" request (sent in parts, the agent takes values in the URL) for lyrics synced on the phone.

Every answer comes from the library first. When the library has nothing, lrclib.net is asked (unless --offline) and what it returns
is kept, so the library fills up with the songs you actually play. Nothing about you is sent or logged: only song names travel.
"""
import json, os, re, socket, sys, threading, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import upstream
from .store import Library

AGENT = 'http://127.0.0.1:8765'
PORT = 8766
LOCK_PORT = 25598                      # the old relay's lock: only one of them runs
RELAY_OK = re.compile(r'^https://lrclib\.net/api/(get|search)\?')
MAX_VALUE = 60_000                     # the agent keeps up to 64 KB per value


class Service:
    def __init__(self, lib, offline=False):
        self.lib, self.offline = lib, offline

    # ---- the two LRCLIB calls
    def get(self, p):
        track, artist = p.get('track_name', ''), p.get('artist_name', '')
        album, dur = p.get('album_name') or None, p.get('duration') or None
        if not track:
            return 400, {'code': 400, 'name': 'MissingParameter', 'message': 'track_name is required'}
        row = self.lib.get(track, artist, album, dur)
        if row is None and not self.offline:
            rec = upstream.get(track, artist, album, dur)       # raises upstream.Unreachable
            if rec and rec.get('id') is not None:
                self.lib.put(rec, 'lrclib', rec['id'])
                row = self.lib.get(track, artist, album, dur)
            elif rec:
                return 200, rec
        if row is None:
            return 404, {'code': 404, 'name': 'TrackNotFound', 'message': 'Failed to find specified track'}
        return 200, self.lib.record(row)

    def search(self, p):
        q, track, artist, album = (p.get(k) or None for k in ('q', 'track_name', 'artist_name', 'album_name'))
        if not (q or track):
            return 400, {'code': 400, 'name': 'MissingParameter', 'message': 'q or track_name is required'}
        rows = self.lib.search(q, track, artist, album)
        if not any(r['synced_lyrics'] for r in rows) and not self.offline:
            for rec in upstream.search(track, artist, q)[:20]:
                if rec.get('id') is not None and (rec.get('syncedLyrics') or rec.get('plainLyrics')):
                    self.lib.put(rec, 'lrclib', rec['id'])
            rows = self.lib.search(q, track, artist, album)
        return 200, [self.lib.record(r) for r in rows]

    def by_id(self, rid):
        row = self.lib.by_id(rid)
        return (200, self.lib.record(row)) if row else (404, {'code': 404, 'name': 'TrackNotFound', 'message': 'No such id'})

    def save(self, rec):
        if not isinstance(rec, dict):
            return 400, {'code': 400, 'name': 'BadRequest', 'message': 'a JSON object is expected'}
        try:
            rid = self.lib.put(rec, 'user')
        except ValueError as e:
            return 400, {'code': 400, 'name': 'BadRequest', 'message': str(e)}
        return 200, self.lib.record(self.lib.by_id(rid))

    def lrclib_url(self, url):
        """The phone's relay request: an lrclib.net URL, answered from the library first."""
        if not RELAY_OK.match(url):
            return 400, None
        u = urllib.parse.urlparse(url)
        p = dict(urllib.parse.parse_qsl(u.query))
        return self.get(p) if u.path.endswith('/get') else self.search(p)


# ------------------------------------------------------------------ HTTP
class Server(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR lets a second program bind a port that is in use; a second copy must fail to start instead.
    allow_reuse_address = os.name != 'nt'
    daemon_threads = True


def make_handler(svc):
    class H(BaseHTTPRequestHandler):
        server_version = 'PhoneBoxLyrics/1'

        def log_message(self, *a):          # no request log: song names are nobody's business
            pass

        def _send(self, status, obj):
            body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type')
            self.end_headers()

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            p = dict(urllib.parse.parse_qsl(u.query))
            try:
                if u.path == '/api/get':
                    return self._send(*svc.get(p))
                m = re.fullmatch(r'/api/get/(\d+)', u.path)
                if m:
                    return self._send(*svc.by_id(int(m.group(1))))
                if u.path == '/api/search':
                    return self._send(*svc.search(p))
                if u.path == '/api/library/stats':
                    return self._send(200, svc.lib.stats())
                if u.path in ('/', '/api', '/api/'):
                    return self._send(200, {'name': 'PhoneBox lyrics', 'routes': ['/api/get', '/api/get/{id}', '/api/search', '/api/library/stats']})
            except upstream.Unreachable as e:
                return self._send(502, {'code': 502, 'name': 'UpstreamUnreachable', 'message': str(e)})
            self._send(404, {'code': 404, 'name': 'NotFound', 'message': 'No such route'})

        def do_POST(self):
            if self.path.split('?')[0] != '/api/library/save':
                return self._send(404, {'code': 404, 'name': 'NotFound', 'message': 'No such route'})
            if self.client_address[0] not in ('127.0.0.1', '::1'):
                return self._send(403, {'code': 403, 'name': 'Forbidden', 'message': 'Saving is only allowed from this computer'})
            n = int(self.headers.get('Content-Length') or 0)
            if n > 256_000:
                return self._send(413, {'code': 413, 'name': 'TooLarge', 'message': 'Too large'})
            try:
                rec = json.loads(self.rfile.read(n).decode('utf-8') or 'null')
            except ValueError:
                return self._send(400, {'code': 400, 'name': 'BadRequest', 'message': 'Not JSON'})
            self._send(*svc.save(rec))
    return H


# ------------------------------------------------------------------ the phone's road, through the agent's webhook store
class Relay:
    def __init__(self, svc, agent=AGENT):
        self.svc, self.agent_url, self.seen, self.last_activity = svc, agent, None, time.time()

    def agent(self, method, path, body=None):
        req = urllib.request.Request(self.agent_url + path, method=method,
                                     data=body if body is not None else (b'' if method == 'POST' else None),
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read().decode('utf-8') or 'null')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def value(self, key):
        item = self.agent('GET', '/api/push/' + key)
        data = item.get('data') if isinstance(item, dict) else None
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                pass
        return data

    def answer(self, req):
        op = req.get('op') or 'fetch'
        try:
            if op == 'save':
                parts = []
                for i in range(int(req.get('parts') or 0)):
                    part = None
                    for _ in range(6):                     # a part can land a moment after the request
                        part = self.value(f'lyrics-save-{req["id"]}-{i}')
                        if isinstance(part, dict):
                            break
                        time.sleep(0.25)
                    if not isinstance(part, dict):
                        return {'status': 400, 'body': ''}
                    parts.append(str(part.get('t', '')))
                status, obj = self.svc.save(json.loads(''.join(parts)))
            else:
                status, obj = self.svc.lrclib_url(str(req.get('url', '')))
        except upstream.Unreachable:
            return {'status': 502, 'body': ''}
        except (ValueError, OSError):
            return {'status': 400, 'body': ''}
        if obj is None:
            return {'status': status, 'body': ''}
        if isinstance(obj, list):                          # keep the best few so the answer fits in one value
            obj = obj[:4]
        body = json.dumps(obj, ensure_ascii=False)
        while isinstance(obj, list) and len(obj) > 1 and len(body.encode('utf-8')) > MAX_VALUE:
            obj = obj[:-1]
            body = json.dumps(obj, ensure_ascii=False)
        return {'status': status, 'body': body}

    def step(self):
        req = self.value('lyrics-req')
        if isinstance(req, dict) and req.get('id') and req['id'] != self.seen:
            self.seen = req['id']
            self.last_activity = time.time()
            res = self.answer(req)
            self.agent('POST', f'/api/push/lyrics-res-{self.seen}?ttl=60', json.dumps(res).encode('utf-8'))
            return True
        return False

    def run(self, stop):
        while not stop.is_set():
            try:
                self.step()
            except (OSError, ValueError):
                stop.wait(3)                                # the agent is not running (yet)
                continue
            stop.wait(0.4)


# ------------------------------------------------------------------ fetching ahead of time
class Prefetcher:
    """Keeps the library ahead of what you listen to, in the background, one lrclib.net request a second at most:
    - the agent's Spotify queue (the next songs, through PhoneBox's own Spotify connection: no extra sign-in), every minute;
    - with the lyrics sign-in (lyrics-library.py spotify-login): the whole playlist or album that is playing, once per 6 hours;
    - the playlists you chose to keep (lyrics-library.py choose), every 6 hours.
    """
    QUEUE_EVERY, LISTS_EVERY = 60, 6 * 3600

    def __init__(self, svc, agent=AGENT, log=print):
        self.svc, self.agent_url, self.log = svc, agent, log
        self.done = {}                                         # context id -> when it was last filled
        self.queue_at = self.lists_at = 0.0
        self.sp = None

    def _agent_json(self, path):
        with urllib.request.urlopen(self.agent_url + path, timeout=20) as r:
            return json.loads(r.read().decode('utf-8') or 'null')

    def _fill(self, songs, why):
        from .fill import fetch_songs
        todo = [x for x in songs if not self.svc.lib.has_synced(x['title'], x['artist'], x.get('duration'))]
        if not todo:
            return
        n = fetch_songs(self.svc.lib, todo, log=lambda *_: None)
        self.log(f'{why}: {len(todo)} songs asked, {n["synced"]} synced, {n["plain"]} plain, {n["none"]} not found, {n["failed"]} failed')

    def queue(self):
        st = self._agent_json('/api/controls/spotify/state')
        if not isinstance(st, dict) or not st.get('connected'):
            return
        items = [st.get('current')] + list(st.get('queue') or [])
        songs = [{'title': t['name'], 'artist': t.get('artist') or '', 'album': '', 'duration': None}
                 for t in items if isinstance(t, dict) and t.get('name') and str(t.get('id', '')).startswith('spotify:track:')]
        self._fill(songs, 'Spotify queue')

    def spotify(self):
        from . import playlists as pl
        if self.sp is None:
            self.sp = pl.Spotify()
        if not self.sp.signed_in():
            return
        now = time.time()
        if self.sp.can_see_playing():
            ctx = self.sp.playing_context()
            if ctx and now - self.done.get(ctx, 0) > self.LISTS_EVERY:
                self.done[ctx] = now
                kind, cid = ctx
                songs = (self.sp.playlist_songs(cid) if kind == 'playlist' else self.sp.album_songs(cid) if kind == 'album'
                         else self.sp.liked_songs())
                self._fill(songs, f'playing {kind}')
        if now - self.lists_at > self.LISTS_EVERY:
            self.lists_at = now
            for item in pl.watched():
                self._fill(pl.songs_of(self.sp, item['id']), f'kept playlist "{item.get("name", item["id"])}"')

    def run(self, stop):
        stop.wait(20)                                          # let the phone's first lookups go first
        while not stop.is_set():
            for job in (self.queue, self.spotify):
                try:
                    job()
                except upstream.Unreachable as e:
                    self.log(f'lrclib.net unreachable: {e}')
                except SystemExit as e:                        # not signed in, and the like
                    self.log(str(e))
                except Exception as e:                         # the agent or Spotify not answering: try again later
                    self.log(f'{job.__name__}: {type(e).__name__}: {e}')
            stop.wait(self.QUEUE_EVERY)


def make_log(path):
    def log(msg):
        line = time.strftime('%Y-%m-%d %H:%M:%S ') + str(msg)
        try:
            if path.exists() and path.stat().st_size > 1_000_000:
                path.replace(path.with_suffix('.old.log'))
            with open(path, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except OSError:
            pass
        try:
            print(line, flush=True)
        except (OSError, ValueError, AttributeError):           # pythonw: no console
            pass
    return log


def serve(lib=None, port=PORT, lan=False, offline=False, relay=True, idle_exit=0, agent=AGENT, prefetch=True):
    from .store import data_dir
    log = make_log(data_dir() / 'server.log')
    try:
        lib = lib or Library()
        svc = Service(lib, offline=offline)
        httpd = Server(('0.0.0.0' if lan else '127.0.0.1', port), make_handler(svc))
    except OSError as e:
        log(f'Not started: port {port} is in use ({e}). Another lyrics server is probably running already.')
        return 1
    except Exception as e:
        log(f'Not started: {type(e).__name__}: {e}')
        raise
    httpd.daemon_threads = True
    stop = threading.Event()
    rel = Relay(svc, agent)
    if relay:
        threading.Thread(target=rel.run, args=(stop,), daemon=True).start()
    if prefetch and not offline:
        threading.Thread(target=Prefetcher(svc, agent, log).run, args=(stop,), daemon=True).start()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log(f'Started: http://{"0.0.0.0" if lan else "127.0.0.1"}:{port}/api  library {svc.lib.path}  '
        f'(full-text search {"on" if svc.lib.fts else "off: this Python has no FTS5"}, {"offline" if offline else "lrclib.net on"})')
    try:
        while not stop.is_set():
            time.sleep(5)
            if idle_exit and time.time() - rel.last_activity > idle_exit:
                break
    except KeyboardInterrupt:
        pass
    stop.set()
    httpd.shutdown()
    log('Stopped.')
    return 0


def check(port=PORT, agent=AGENT):
    """What is in the way, step by step, for when port 8766 does not answer."""
    import platform, sqlite3
    from .store import data_dir
    ok = lambda b: 'OK  ' if b else 'FAIL'
    print(f'Python {platform.python_version()} at {sys.executable}')
    try:
        c = sqlite3.connect(':memory:')
        c.execute('CREATE VIRTUAL TABLE t USING fts5(a)')
        fts = True
    except sqlite3.OperationalError:
        fts = False
    print(f'{ok(True)} SQLite {sqlite3.sqlite_version}, full-text search (FTS5): {"yes" if fts else "no (search still works, slower)"}')
    d = data_dir()
    print(f'{ok(os.access(d, os.W_OK))} library folder {d}')
    logf = d / 'server.log'
    if logf.exists():
        tail = logf.read_text(encoding='utf-8', errors='replace').splitlines()[-5:]
        print('     last lines of server.log:\n       ' + '\n       '.join(tail))
    s = socket.socket()
    try:
        s.bind(('127.0.0.1', port))
        busy = False
    except OSError:
        busy = True
    finally:
        s.close()
    up = None
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/library/stats', timeout=4) as r:
            up = json.loads(r.read().decode('utf-8'))
    except Exception as e:
        err = e
    if up:
        print(f'{ok(True)} lyrics server answers on port {port}: {up.get("tracks")} songs, {up.get("synced")} synced')
    elif busy:
        print(f'{ok(False)} port {port} is taken by another program that is not the lyrics server ({err})')
    else:
        print(f'{ok(False)} nothing on port {port}: the lyrics server is not running. Start it:  python tools/lyrics-server.py')
    l = socket.socket()
    try:
        l.bind(('127.0.0.1', LOCK_PORT))
        old = False
    except OSError:
        old = not up
    finally:
        l.close()
    if old:
        print(f'{ok(False)} the OLD lyrics relay is still running (it holds port {LOCK_PORT}); it stops by itself after 20 idle minutes, '
              'or end "pythonw.exe" in Task Manager')
    try:
        with urllib.request.urlopen(agent + '/api/controls/spotify/state', timeout=20) as r:
            st = json.loads(r.read().decode('utf-8'))
        print(f'{ok(True)} PhoneBox agent answers on {agent}; its Spotify connection: '
              + ('connected' if st.get('connected') else 'not connected (queue look-ahead off)'))
    except Exception as e:
        print(f'{ok(False)} PhoneBox agent on {agent}: {e}')
    try:
        rec = upstream.get('Coney Island', 'Taylor Swift', None, 275)
        print(f'{ok(bool(rec))} lrclib.net reachable from this computer' + ('' if rec else ' but returned nothing for the test song'))
    except upstream.Unreachable as e:
        print(f'{ok(False)} lrclib.net NOT reachable from this computer ({e}): only the library and your own syncs will work')
    from . import playlists as pl
    sp = pl.Spotify()
    print(f'{ok(sp.signed_in())} lyrics sign-in to Spotify' + ('' if sp.signed_in() else ': not yet (python tools/lyrics-library.py spotify-login)')
          + ('' if not sp.signed_in() or sp.can_see_playing() else ' (old sign-in without "what is playing": run spotify-login again)'))
    w = pl.watched()
    print(f'     playlists kept filled: {", ".join(x.get("name", x["id"]) for x in w) if w else "none yet (python tools/lyrics-library.py choose)"}')
