"""
Where the song lists come from, so lyrics are fetched only for songs you listen to:

* Spotify, with your own Spotify app (the same Client ID PhoneBox's settings use is fine). PhoneBox's own Spotify connection
  cannot read playlists (it only asked for playback rights), so this signs in once more with read-only rights:
  playlist-read-private, playlist-read-collaborative, user-library-read, user-read-currently-playing. The sign-in is PKCE (no client secret), and the token is
  kept next to the library (spotify-token.json). Add http://127.0.0.1:8767/callback to the app's Redirect URIs in
  developer.spotify.com first.
* A CSV file, for example from Exportify, or any CSV with title / artist / album / duration columns.
* Spotify's own account-data download ("Your Library": Playlist1.json, YourLibrary.json).

Each song is a dict: {title, artist, album, duration (seconds or None), source}.
"""
import base64, csv, hashlib, http.server, json, os, re, secrets, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
from pathlib import Path

from .store import data_dir

REDIRECT = 'http://127.0.0.1:8767/callback'
# read-only: your playlists, Liked Songs, and which playlist is playing (to fetch its lyrics ahead of time)
SCOPES = 'playlist-read-private playlist-read-collaborative user-library-read user-read-currently-playing'
API = os.environ.get('PHONEBOX_SPOTIFY_API', 'https://api.spotify.com/v1/')                  # changeable for tests
ACCOUNTS = os.environ.get('PHONEBOX_SPOTIFY_ACCOUNTS', 'https://accounts.spotify.com')


# ------------------------------------------------------------------ Spotify
def phonebox_client_id():
    """The Client ID saved in PhoneBox's desktop settings (%APPDATA%\\PhoneBox\\config.json), if there is one."""
    base = os.environ.get('APPDATA')
    if not base:
        return None
    try:
        cfg = json.loads((Path(base) / 'PhoneBox' / 'config.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    controls = next((v for k, v in cfg.items() if k.lower() == 'controls' and isinstance(v, dict)), {})
    return next((v for k, v in controls.items() if k.lower() == 'spotifyclientid' and v), None)


class Spotify:
    def __init__(self, client_id=None, token_file=None):
        self.client_id = client_id or os.environ.get('SPOTIFY_CLIENT_ID') or phonebox_client_id()
        self.token_file = Path(token_file or (data_dir() / 'spotify-token.json'))
        self.tok = None
        if self.token_file.exists():
            try:
                self.tok = json.loads(self.token_file.read_text(encoding='utf-8'))
            except ValueError:
                self.tok = None
        if not self.client_id and self.tok:
            self.client_id = self.tok.get('client_id')

    def _save(self, tok):
        tok['client_id'] = self.client_id
        tok['expires_at'] = time.time() + int(tok.get('expires_in', 3600)) - 60
        if not tok.get('refresh_token') and self.tok:
            tok['refresh_token'] = self.tok.get('refresh_token')
        self.tok = tok
        self.token_file.write_text(json.dumps(tok), encoding='utf-8')
        try:
            os.chmod(self.token_file, 0o600)
        except OSError:
            pass

    def _token_request(self, fields):
        req = urllib.request.Request(ACCOUNTS + '/api/token', data=urllib.parse.urlencode(fields).encode(),
                                     headers={'Content-Type': 'application/x-www-form-urlencoded'})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode('utf-8'))

    def login(self, open_browser=True):
        if not self.client_id:
            raise SystemExit('No Spotify Client ID: pass --client-id, set SPOTIFY_CLIENT_ID, or save one in PhoneBox settings.')
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        state = secrets.token_urlsafe(16)
        url = 'https://accounts.spotify.com/authorize?' + urllib.parse.urlencode({
            'client_id': self.client_id, 'response_type': 'code', 'redirect_uri': REDIRECT, 'scope': SCOPES,
            'state': state, 'code_challenge_method': 'S256', 'code_challenge': challenge})
        got = {}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                if q.get('state') == state:
                    got.update(q)
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                ok = 'code' in got
                self.wfile.write(('<p style="font:16px system-ui">' + ('Signed in. You can close this tab.' if ok else
                                  'Sign-in did not finish: ' + (got.get('error') or 'no code')) + '</p>').encode())

        srv = http.server.HTTPServer(('127.0.0.1', 8767), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print('Open this page to sign in to Spotify (read-only rights):\n  ' + url, flush=True)
        if open_browser:
            webbrowser.open(url)
        t0 = time.time()
        while not got and time.time() - t0 < 300:
            time.sleep(0.3)
        srv.shutdown()
        if 'code' not in got:
            raise SystemExit('Spotify sign-in did not finish (%s).' % (got.get('error') or 'timed out'))
        self._save(self._token_request({'client_id': self.client_id, 'grant_type': 'authorization_code', 'code': got['code'],
                                        'redirect_uri': REDIRECT, 'code_verifier': verifier}))

    def token(self):
        if not self.tok:
            raise SystemExit('Not signed in to Spotify yet: run  python tools/lyrics-library.py spotify-login')
        if time.time() >= self.tok.get('expires_at', 0):
            self._save(self._token_request({'client_id': self.client_id, 'grant_type': 'refresh_token',
                                            'refresh_token': self.tok['refresh_token']}))
        return self.tok['access_token']

    def call(self, path_or_url):
        url = path_or_url if path_or_url.startswith(('https://', 'http://')) else API + path_or_url
        for attempt in range(4):
            req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + self.token()})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    return json.loads(r.read().decode('utf-8'))
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    time.sleep(min(30, int(e.headers.get('Retry-After') or 2)))
                    continue
                if e.code == 401 and attempt == 0:
                    self.tok['expires_at'] = 0
                    continue
                raise

    def pages(self, path):
        page = self.call(path)
        while page:
            yield from page.get('items') or []
            page = self.call(page['next']) if page.get('next') else None

    def playlists(self):
        return [{'id': p['id'], 'name': p.get('name') or '', 'tracks': ((p.get('tracks') or p.get('items') or {}).get('total'))}
                for p in self.pages('me/playlists?limit=50') if p]

    def playlist_songs(self, pid):
        try:
            items = list(self.pages(f'playlists/{pid}/items?limit=50&additional_types=track'))
        except urllib.error.HTTPError as e:      # older API name of the same list
            if e.code not in (403, 404):
                raise
            items = list(self.pages(f'playlists/{pid}/tracks?limit=50'))
        return [s for s in (_song(i.get('item') or i.get('track')) for i in items) if s]

    def signed_in(self):
        return bool(self.tok and self.tok.get('refresh_token') and self.client_id)

    def can_see_playing(self):
        return 'user-read-currently-playing' in str((self.tok or {}).get('scope', ''))

    def playing_context(self):
        """(kind, id) of what is playing: ('playlist', id), ('album', id), ('collection', None) for Liked Songs, or None."""
        req = urllib.request.Request(API + 'me/player/currently-playing', headers={'Authorization': 'Bearer ' + self.token()})
        with urllib.request.urlopen(req, timeout=15) as r:
            if r.status == 204:
                return None
            data = json.loads(r.read().decode('utf-8') or 'null') or {}
        uri = ((data.get('context') or {}).get('uri') or '')
        m = re.match(r'spotify:(?:user:[^:]+:)?(playlist|album|collection)(?::([A-Za-z0-9]{22}))?', uri)
        return (m.group(1), m.group(2)) if m else None

    def album_songs(self, aid):
        album = self.call(f'albums/{aid}')
        out = []
        for t in self.pages(f'albums/{aid}/tracks?limit=50'):
            t = dict(t, album={'name': album.get('name', '')})
            s = _song(t)
            if s:
                out.append(s)
        return out

    def liked_songs(self):
        return [s for s in (_song(i.get('track')) for i in self.pages('me/tracks?limit=50')) if s]


def _song(t):
    if not t or t.get('type', 'track') != 'track' or not t.get('name'):
        return None
    return {'title': t['name'], 'artist': ', '.join(a.get('name', '') for a in t.get('artists') or []),
            'album': (t.get('album') or {}).get('name') or '', 'duration': (t.get('duration_ms') or 0) / 1000 or None,
            'source': 'spotify'}


def playlist_id(text):
    m = re.search(r'playlist[/:]([A-Za-z0-9]{22})', text or '')
    return m.group(1) if m else (text if re.fullmatch(r'[A-Za-z0-9]{22}', text or '') else None)


# ------------------------------------------------------------------ playlists kept filled at all times
def _watch_file():
    return data_dir() / 'watched-playlists.json'


def watched():
    """[{id, name}] of the playlists whose lyrics are kept in the library at all times ('liked' = Liked Songs)."""
    try:
        return json.loads(_watch_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []


def set_watched(items):
    _watch_file().write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding='utf-8')


def songs_of(sp, item_id):
    return sp.liked_songs() if item_id == 'liked' else sp.playlist_songs(item_id)


# ------------------------------------------------------------------ files
def _col(row, *names):
    low = {k.strip().lower(): v for k, v in row.items() if k}
    for n in names:
        if low.get(n):
            return low[n].strip()
    return ''


def _seconds(v):
    v = (v or '').strip()
    if not v:
        return None
    if ':' in v:
        mm, ss = v.rsplit(':', 1)
        return int(mm) * 60 + float(ss)
    x = float(v)
    return x / 1000 if x > 3600 else x           # Exportify gives milliseconds


def songs_from_csv(path):
    with open(path, newline='', encoding='utf-8-sig') as f:
        out = []
        for row in csv.DictReader(f):
            title = _col(row, 'track name', 'title', 'track', 'name', 'song')
            if not title:
                continue
            artist = _col(row, 'artist name(s)', 'artist name', 'artist', 'artists')
            out.append({'title': title, 'artist': artist.split(';')[0], 'album': _col(row, 'album name', 'album'),
                        'duration': _seconds(_col(row, 'duration (ms)', 'duration_ms', 'duration', 'length')), 'source': 'csv'})
    return out


def songs_from_export(path):
    """Spotify's account data (Playlist1.json / YourLibrary.json); no lengths in there, so matching leans on the names."""
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    out = []
    for pl in data.get('playlists') or []:
        for it in pl.get('items') or []:
            t = it.get('track') or {}
            if t.get('trackName'):
                out.append({'title': t['trackName'], 'artist': t.get('artistName', ''), 'album': t.get('albumName', ''),
                            'duration': None, 'source': 'export'})
    for t in data.get('tracks') or []:
        if t.get('track'):
            out.append({'title': t['track'], 'artist': t.get('artist', ''), 'album': t.get('album', ''), 'duration': None, 'source': 'export'})
    return out


def dedupe(songs):
    from .store import artist_key, title_key
    seen, out = set(), []
    for s in songs:
        k = (title_key(s['title']), artist_key(s['artist']), round(s['duration'] or 0))
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out
