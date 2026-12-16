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
import json, re, socket, sys, threading, time, urllib.error, urllib.parse, urllib.request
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


def serve(lib=None, port=PORT, lan=False, offline=False, relay=True, idle_exit=0, agent=AGENT):
    lock = socket.socket()
    try:
        lock.bind(('127.0.0.1', LOCK_PORT))
    except OSError:
        print('The lyrics server (or the old relay) is already running.', file=sys.stderr)
        return 1
    svc = Service(lib or Library(), offline=offline)
    httpd = ThreadingHTTPServer(('0.0.0.0' if lan else '127.0.0.1', port), make_handler(svc))
    httpd.daemon_threads = True
    stop = threading.Event()
    rel = Relay(svc, agent)
    if relay:
        threading.Thread(target=rel.run, args=(stop,), daemon=True).start()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(f'PhoneBox lyrics: http://{"0.0.0.0" if lan else "127.0.0.1"}:{port}/api  library {svc.lib.path}', flush=True)
    try:
        while not stop.is_set():
            time.sleep(5)
            if idle_exit and time.time() - rel.last_activity > idle_exit:
                break
    except KeyboardInterrupt:
        pass
    stop.set()
    httpd.shutdown()
    return 0
