#!/usr/bin/env python3
"""
Tests for the lyrics library and server (tools/lyrics/), with a stand-in LRCLIB and a stand-in agent webhook store on this
computer: nothing goes to the internet. The lyrics in here are made up.

    python tools/test-lyrics.py -v
"""
import csv, json, os, socket, sys, tempfile, threading, time, unittest, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
TMP = tempfile.mkdtemp(prefix='pb-lyrics-')
os.environ['PHONEBOX_LYRICS_DIR'] = TMP


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---- a stand-in LRCLIB with two versions of one made-up song
FAKE_PORT = free_port()
os.environ['PHONEBOX_LRCLIB'] = f'http://127.0.0.1:{FAKE_PORT}/api'
os.environ['PHONEBOX_SPOTIFY_API'] = f'http://127.0.0.1:{FAKE_PORT}/v1/'          # the same stand-in plays Spotify's Web API
os.environ['PHONEBOX_SPOTIFY_ACCOUNTS'] = f'http://127.0.0.1:{FAKE_PORT}'
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lyrics import playlists, server, store, upstream  # noqa: E402
from lyrics.fill import export_lrc, fetch_songs, import_lrc  # noqa: E402

SYNCED = '[00:01.00] First line here\n[00:05.50] Second line here\n[00:09.00][00:20.00] Chorus line\n[00:14.00] \n'
UPSTREAM = [
    {'id': 101, 'name': 'Harbor Lights', 'trackName': 'Harbor Lights', 'artistName': 'The Paper Kites', 'albumName': 'Studio',
     'duration': 275.0, 'instrumental': False, 'plainLyrics': 'First line here', 'syncedLyrics': SYNCED},
    {'id': 102, 'name': 'Harbor Lights (Live)', 'trackName': 'Harbor Lights', 'artistName': 'The Paper Kites', 'albumName': 'Live',
     'duration': 301.0, 'instrumental': False, 'plainLyrics': 'Live words', 'syncedLyrics': None},
]
CALLS = []
def sp_track(name, artist, ms):
    return {'type': 'track', 'name': name, 'artists': [{'name': artist}], 'album': {'name': 'Studio'}, 'duration_ms': ms, 'uri': 'spotify:track:' + 'x' * 22}
PID = 'P' * 22
SPOTIFY = {
    'me/playlists': ({'items': [{'id': PID, 'name': 'Road trip', 'tracks': {'total': 2}}], 'next': None}, 200),
    f'playlists/{PID}/items': ({'items': [{'item': sp_track('Harbor Lights', 'The Paper Kites', 275000)},
                                          {'item': sp_track('Unknown Song', 'Nobody', 200000)}], 'next': None}, 200),
    'me/tracks': ({'items': [{'track': sp_track('Harbor Lights', 'The Paper Kites', 301000)}], 'next': None}, 200),
    'me/player/currently-playing': ({'is_playing': True, 'context': {'type': 'playlist', 'uri': f'spotify:playlist:{PID}'},
                                     'item': sp_track('Harbor Lights', 'The Paper Kites', 275000)}, 200),
}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = dict(urllib.parse.parse_qsl(u.query))
        CALLS.append((u.path, p))
        if u.path == '/api/get':
            hit = [r for r in UPSTREAM if r['trackName'].lower() == p.get('track_name', '').lower()
                   and (not p.get('duration') or abs(r['duration'] - float(p['duration'])) <= 2)]
            body, code = (hit[0], 200) if hit else ({'code': 404}, 404)
        elif u.path == '/api/search':
            body, code = [r for r in UPSTREAM if p.get('track_name', '').lower() in r['trackName'].lower()], 200
        elif u.path.startswith('/v1/'):
            body, code = SPOTIFY.get(u.path[4:], ({'error': 'nope'}, 404)) if self.headers.get('Authorization') == 'Bearer tok' else ({}, 401)
        else:
            body, code = {}, 404
        b = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)


# ---- a stand-in for the agent's webhook store (/api/push/<key>)
PUSH = {}
SPOTIFY_STATE = {'connected': True, 'current': {'id': 'spotify:track:' + 'a' * 22, 'name': 'Harbor Lights', 'artist': 'The Paper Kites'},
                 'queue': [{'id': 'spotify:track:' + 'b' * 22, 'name': 'Unknown Song', 'artist': 'Nobody'},
                           {'id': 'spotify:episode:' + 'c' * 22, 'name': 'A podcast', 'artist': 'Show'}]}


class Agent(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _key(self):
        u = urllib.parse.urlparse(self.path)
        return u.path[len('/api/push/'):], dict(urllib.parse.parse_qsl(u.query))

    def do_GET(self):
        if self.path.startswith('/api/controls/spotify/state'):
            b = json.dumps(SPOTIFY_STATE).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        k, _ = self._key()
        if k not in PUSH:
            self.send_response(404)
            self.end_headers()
            return
        b = json.dumps({'key': k, 'data': PUSH[k]}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        k, q = self._key()
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n).decode() if n else ''
        PUSH[k] = q['value'] if 'value' in q else body
        assert len(self.path) < 8192, 'the agent (Kestrel) refuses request lines over 8 KB'
        self.send_response(200)
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'{}')


def start(handler, port):
    srv = ThreadingHTTPServer(('127.0.0.1', port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


start(Fake, FAKE_PORT)
AGENT_PORT = free_port()
start(Agent, AGENT_PORT)


def http(url, data=None):
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read()), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'null'), e.headers


class Names(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(store.clean_title('Song (feat. X) - 2011 Remaster'), 'Song')
        self.assertEqual(store.clean_artist('A, B & C'), 'A')
        self.assertEqual(store.title_key('Señorita (Live)'), store.title_key('senorita'))
        self.assertEqual(store.artist_key('The Paper Kites'), store.artist_key('paper kites'))

    def test_lrc(self):
        tags, lines = store.parse_lrc('[ti:T]\n[length:4:35]\n[offset:+500]\n' + SYNCED)
        self.assertEqual(tags['ti'], 'T')
        self.assertEqual(tags['length'], 275)
        self.assertEqual(len(lines), 5)                     # the chorus has two stamps
        self.assertAlmostEqual(lines[0][0], 1.5)
        _, w = store.parse_lrc('[00:01.00] <00:01.00> Hello <00:01.40> world')
        self.assertEqual(w[0][1], 'Hello world')
        self.assertTrue(store.has_word_sync('[00:01.00] <00:01.00> Hi'))
        self.assertEqual(store.build_lrc([(65.5, 'x')]), '[01:05.50] x\n')


class Library(unittest.TestCase):
    def setUp(self):
        self.lib = store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'l.sqlite')

    def test_get_prefers_own_sync_and_duration(self):
        self.lib.put(UPSTREAM[0], 'lrclib', 101)
        self.lib.put(UPSTREAM[1], 'lrclib', 102)
        self.assertEqual(self.lib.get('Harbor Lights', 'The Paper Kites', None, 301)['id'], 2)
        self.assertEqual(self.lib.get('harbor lights', 'paper kites', None, 276)['source_id'], '101')
        self.assertIsNone(self.lib.get('Harbor Lights', 'The Paper Kites', None, 200))
        self.lib.put({'trackName': 'Harbor Lights', 'artistName': 'The Paper Kites', 'duration': 275, 'syncedLyrics': '[00:00.50] mine'}, 'user')
        self.assertEqual(self.lib.get('Harbor Lights', 'The Paper Kites', None, 275)['source'], 'user')
        # a second save of the same song replaces the first, a second fetch of the same LRCLIB id updates it
        self.lib.put({'trackName': 'Harbor Lights', 'artistName': 'The Paper Kites', 'duration': 275.4, 'syncedLyrics': '[00:00.60] mine'}, 'user')
        self.lib.put(UPSTREAM[0], 'lrclib', 101)
        self.assertEqual(self.lib.stats()['tracks'], 3)

    def test_search_and_misses(self):
        self.lib.put(UPSTREAM[0], 'lrclib', 101)
        self.assertEqual(len(self.lib.search('harbor')), 1)
        self.assertEqual(len(self.lib.search(track='Harbor Lights', artist='Paper Kites')), 1)
        self.assertEqual(self.lib.search('nothing like it'), [])
        self.lib.note_miss('Gone', 'Nobody', 200)
        self.assertTrue(self.lib.missed_recently('Gone', 'Nobody', 201))
        self.assertFalse(self.lib.missed_recently('Gone', 'Nobody', 201, days=0))

    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            self.lib.put({'trackName': '', 'artistName': 'x'}, 'user')
        with self.assertRaises(ValueError):
            self.lib.put({'trackName': 'x', 'syncedLyrics': 'no stamps'}, 'user')


class Files(unittest.TestCase):
    def test_lrc_roundtrip_and_csv(self):
        d = Path(tempfile.mkdtemp(dir=TMP))
        (d / 'The Paper Kites - Harbor Lights.lrc').write_text(SYNCED, encoding='utf-8')
        (d / 'tagged.lrc').write_text('[ti:Tagged Song]\n[ar:Someone]\n[length:3:00]\n' + SYNCED, encoding='utf-8')
        lib = store.Library(d / 'l.sqlite')
        self.assertEqual(import_lrc(lib, [d], log=lambda *_: None), 2)
        self.assertEqual(lib.get('Tagged Song', 'Someone', None, 180)['source'], 'file')
        self.assertIsNotNone(lib.get('Harbor Lights', 'The Paper Kites'))
        self.assertEqual(export_lrc(lib, d / 'out', log=lambda *_: None), 2)
        with open(d / 'p.csv', 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['Track Name', 'Artist Name(s)', 'Album Name', 'Duration (ms)'])
            w.writerow(['Harbor Lights', 'The Paper Kites;Other', 'Studio', '275000'])
            w.writerow(['Harbor Lights', 'The Paper Kites', 'Studio', '275000'])
        songs = playlists.dedupe(playlists.songs_from_csv(d / 'p.csv'))
        self.assertEqual(songs, [{'title': 'Harbor Lights', 'artist': 'The Paper Kites', 'album': 'Studio', 'duration': 275.0, 'source': 'csv'}])
        self.assertEqual(playlists.playlist_id('https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=x'), '37i9dQZF1DXcBWIGoYBM5M')

    def test_fetch_songs(self):
        lib = store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'l.sqlite')
        songs = [{'title': 'Harbor Lights', 'artist': 'The Paper Kites', 'album': 'Studio', 'duration': 275},
                 {'title': 'Harbor Lights - Live', 'artist': 'The Paper Kites', 'album': '', 'duration': 301},
                 {'title': 'Unknown Song', 'artist': 'Nobody', 'album': '', 'duration': 200}]
        n = fetch_songs(lib, songs, log=lambda *_: None)
        self.assertEqual((n['synced'], n['plain'], n['none']), (1, 1, 1))
        CALLS.clear()
        n = fetch_songs(lib, songs, log=lambda *_: None)
        self.assertEqual((n['had'], n['skipped']), (1, 2))     # plain-only and missing songs are not asked again for 14 days
        self.assertEqual(CALLS, [])
        n = fetch_songs(lib, songs, retry_days=0, log=lambda *_: None)
        self.assertEqual(n['skipped'], 0)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'l.sqlite')
        cls.svc = server.Service(cls.lib)
        cls.port = free_port()
        cls.httpd = start(server.make_handler(cls.svc), cls.port)
        cls.base = f'http://127.0.0.1:{cls.port}/api'

    def test_get_fills_library_from_upstream(self):
        CALLS.clear()
        s, rec, h = http(self.base + '/get?track_name=Harbor%20Lights&artist_name=The%20Paper%20Kites&duration=275')
        self.assertEqual(s, 200)
        self.assertEqual(h['Access-Control-Allow-Origin'], '*')
        self.assertEqual(rec['syncedLyrics'], SYNCED)
        self.assertEqual(set(rec) >= {'id', 'name', 'trackName', 'artistName', 'albumName', 'duration', 'instrumental',
                                      'plainLyrics', 'syncedLyrics', 'hasWordSync'}, True)
        CALLS.clear()
        s, rec2, _ = http(self.base + '/get?track_name=Harbor%20Lights&artist_name=The%20Paper%20Kites&duration=276')
        self.assertEqual((s, rec2['id']), (200, rec['id']))
        self.assertEqual(CALLS, [])                           # the second time it comes from the library
        s, rec3, _ = http(self.base + f'/get/{rec["id"]}')
        self.assertEqual(rec3['trackName'], 'Harbor Lights')

    def test_404_and_search_and_save(self):
        s, body, _ = http(self.base + '/get?track_name=Nope&artist_name=None')
        self.assertEqual((s, body['code']), (404, 404))
        s, hits, _ = http(self.base + '/search?track_name=Harbor')
        self.assertEqual(s, 200)
        self.assertTrue(any(h['syncedLyrics'] for h in hits))
        mine = {'trackName': 'My Own Song', 'artistName': 'Me', 'duration': 120, 'syncedLyrics': '[00:02.00] la la'}
        s, saved, _ = http(self.base + '/library/save', json.dumps(mine).encode())
        self.assertEqual((s, saved['source']), (200, 'user'))
        s, body, _ = http(self.base + '/library/save', b'{"trackName": "x", "syncedLyrics": "no"}')
        self.assertEqual(s, 400)

    def test_offline_and_unreachable(self):
        svc = server.Service(store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'o.sqlite'), offline=True)
        self.assertEqual(svc.get({'track_name': 'Harbor Lights', 'artist_name': 'The Paper Kites'})[0], 404)
        old = upstream.BASE
        upstream.BASE = f'http://127.0.0.1:{free_port()}/api'
        try:
            with self.assertRaises(upstream.Unreachable):
                server.Service(store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'u.sqlite')).get({'track_name': 'X', 'artist_name': 'Y'})
        finally:
            upstream.BASE = old


class PhoneRoad(unittest.TestCase):
    """The phone's requests through the agent's webhook store, as widgets/music.js sends them."""

    def setUp(self):
        PUSH.clear()
        self.lib = store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'r.sqlite')
        self.relay = server.Relay(server.Service(self.lib), f'http://127.0.0.1:{AGENT_PORT}')

    def push(self, key, obj):
        q = urllib.parse.quote(json.dumps(obj))
        urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{AGENT_PORT}/api/push/{key}?ttl=40&value={q}', data=b'', method='POST'))

    def result(self, rid):
        v = PUSH[f'lyrics-res-{rid}']
        return json.loads(v) if isinstance(v, str) else v

    def test_fetch(self):
        self.push('lyrics-req', {'id': 'a1', 'url': 'https://lrclib.net/api/get?track_name=Harbor%20Lights&artist_name=The%20Paper%20Kites&duration=275'})
        self.assertTrue(self.relay.step())
        self.assertFalse(self.relay.step())                   # the same request is answered once
        res = self.result('a1')
        self.assertEqual(res['status'], 200)
        self.assertEqual(json.loads(res['body'])['syncedLyrics'], SYNCED)
        self.push('lyrics-req', {'id': 'a2', 'url': 'https://evil.example/api/get?x=1'})
        self.relay.step()
        self.assertEqual(self.result('a2')['status'], 400)

    def test_save_in_parts(self):
        lines = ''.join('[00:%02d.00] línea número %d con acentos ñ\n' % (i % 60, i) for i in range(160))
        rec = json.dumps({'trackName': 'Canción', 'artistName': 'Alguien', 'duration': 200, 'syncedLyrics': lines})
        parts, cur = [], ''
        for ch in rec:                                        # the same split as the phone: every URL under 6000 characters
            if len(urllib.parse.quote(json.dumps({'t': cur + ch}))) > 5000:
                parts.append(cur)
                cur = ''
            cur += ch
        parts.append(cur)
        self.assertGreater(len(parts), 2)
        for i, p in enumerate(parts):
            self.push(f'lyrics-save-s1-{i}', {'t': p})
        self.push('lyrics-req', {'id': 's1', 'op': 'save', 'parts': len(parts)})
        self.relay.step()
        res = self.result('s1')
        self.assertEqual(res['status'], 200)
        self.assertEqual(self.lib.get('Canción', 'Alguien', None, 200)['synced_lyrics'], lines)


class NoFts(unittest.TestCase):
    def test_search_without_fts5(self):
        lib = store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'n.sqlite')
        lib.put(UPSTREAM[0], 'lrclib', 101)
        lib.fts = False                                    # as on a Python whose SQLite has no FTS5
        self.assertEqual(len(lib.search('harbor paper')), 1)
        self.assertEqual(lib.search('harbor nothing'), [])


class Ahead(unittest.TestCase):
    """Fetching ahead of time: the agent's queue, the playing playlist, the chosen playlists."""

    def setUp(self):
        self.lib = store.Library(Path(tempfile.mkdtemp(dir=TMP)) / 'a.sqlite')
        self.svc = server.Service(self.lib)
        self.logs = []
        self.pf = server.Prefetcher(self.svc, f'http://127.0.0.1:{AGENT_PORT}', self.logs.append)

    def sign_in(self, scope):
        tok = Path(TMP) / 'spotify-token.json'
        tok.write_text(json.dumps({'access_token': 'tok', 'refresh_token': 'r', 'expires_at': time.time() + 3000, 'client_id': 'cid', 'scope': scope}))
        self.pf.sp = playlists.Spotify(token_file=tok)

    def test_queue_needs_no_sign_in(self):
        self.pf.queue()
        self.assertIsNotNone(self.lib.get('Harbor Lights', 'The Paper Kites', None, 275))
        self.assertTrue(self.lib.missed_recently('Unknown Song', 'Nobody', None))
        self.assertFalse(any('podcast' in str(c).lower() for c in CALLS))
        CALLS.clear()
        self.pf.queue()                                     # the next minute: nothing new to ask
        self.assertEqual(CALLS, [])

    def test_playing_playlist_and_kept_lists(self):
        self.sign_in('playlist-read-private user-library-read user-read-currently-playing')
        playlists.set_watched([{'id': 'liked', 'name': 'Liked Songs'}])
        self.pf.spotify()
        self.assertTrue(any('playing playlist' in l for l in self.logs), self.logs)
        self.assertTrue(any('Liked Songs' in l for l in self.logs), self.logs)
        self.assertIsNotNone(self.lib.get('Harbor Lights', 'The Paper Kites', None, 275))   # from the playlist
        self.assertIsNotNone(self.lib.get('Harbor Lights', 'The Paper Kites', None, 301))   # the live one, from Liked Songs
        n = len(self.logs)
        self.pf.spotify()                                   # within 6 hours: not again
        self.assertEqual(len(self.logs), n)
        playlists.set_watched([])

    def test_old_sign_in_without_playing_right(self):
        self.sign_in('playlist-read-private')
        self.pf.spotify()
        self.assertFalse(any('playing' in l for l in self.logs))

    def test_choose_set(self):
        tok = Path(TMP) / 'spotify-token.json'
        tok.write_text(json.dumps({'access_token': 'tok', 'refresh_token': 'r', 'expires_at': time.time() + 3000, 'client_id': 'cid', 'scope': ''}))
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        out = subprocess.run([sys.executable, os.path.join(here, 'lyrics-library.py'), '--db', str(Path(TMP) / 'c.sqlite'), 'choose',
                              '--set', 'road', 'liked'], capture_output=True, text=True, env=os.environ, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('Road trip, Liked Songs', out.stdout)
        self.assertEqual([w['id'] for w in playlists.watched()], [PID, 'liked'])
        self.assertIn('new synced: 1', out.stdout)
        playlists.set_watched([])


class Start(unittest.TestCase):
    def test_second_copy_and_check(self):
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        port = free_port()
        cmd = [sys.executable, os.path.join(here, 'lyrics-server.py'), '--port', str(port), '--offline', '--no-relay']
        first = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=os.environ)
        try:
            for _ in range(50):
                try:
                    urllib.request.urlopen(f'http://127.0.0.1:{port}/api/library/stats', timeout=1)
                    break
                except OSError:
                    time.sleep(0.1)
            second = subprocess.run(cmd, capture_output=True, text=True, env=os.environ, timeout=30)
            self.assertEqual(second.returncode, 1)
            self.assertIn('in use', second.stdout + second.stderr)
            chk = subprocess.run(cmd[:2] + ['--port', str(port), '--check'], capture_output=True, text=True, env=os.environ, timeout=60)
            self.assertIn(f'lyrics server answers on port {port}', chk.stdout, chk.stdout + chk.stderr)
            self.assertIn('Started:', (Path(TMP) / 'server.log').read_text(encoding='utf-8'))
        finally:
            first.terminate()
            first.wait(10)


if __name__ == '__main__':
    unittest.main()
