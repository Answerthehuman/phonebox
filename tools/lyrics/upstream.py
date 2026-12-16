"""
Asking lrclib.net for one song at a time, politely: a clear User-Agent, at most one request per second from this process, and only
the song's title, artist, album and length are sent. The base URL can be changed (PHONEBOX_LRCLIB) for tests or a mirror.
"""
import json, os, threading, time, urllib.error, urllib.parse, urllib.request

BASE = os.environ.get('PHONEBOX_LRCLIB', 'https://lrclib.net/api').rstrip('/')
UA = 'PhoneBox lyrics library (https://github.com/Answerthehuman/phonebox)'
MAX_OFF = 6.0      # seconds: a hit further than this from the playing track is another version (live, remix, radio edit)

_gate = threading.Lock()
_last = [0.0]


class Unreachable(Exception):
    pass


def _get(path, params, timeout=12):
    url = BASE + path + '?' + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, '')})
    with _gate:
        wait = 1.0 - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8') or 'null')
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):           # 400: LRCLIB wants a length for /get; treated as "not found" here
            return None
        raise Unreachable('HTTP %d' % e.code)
    except (OSError, ValueError) as e:
        raise Unreachable(str(e))


def get(track, artist, album=None, duration=None):
    p = {'track_name': track, 'artist_name': artist, 'album_name': album}
    if duration:
        p['duration'] = str(int(round(float(duration))))
    return _get('/get', p)


def search(track=None, artist=None, q=None):
    res = _get('/search', {'track_name': track, 'artist_name': artist, 'q': q})
    return res if isinstance(res, list) else []


def best(records, duration=None):
    """Synced first, then the closest length; nothing further than MAX_OFF from `duration`."""
    ranked = []
    for r in records or []:
        d = abs(float(r['duration']) - float(duration)) if duration and r.get('duration') else 0.0
        if d > MAX_OFF:
            continue
        ranked.append((0 if r.get('syncedLyrics') else 1 if r.get('plainLyrics') else 2, d, r))
    ranked.sort(key=lambda x: x[:2])
    return ranked[0][2] if ranked and ranked[0][0] < 2 else None


def find(track, artist, album=None, duration=None):
    """The record for one song: `get` (strict: album and length), then `search` (forgiving), as the Music page does."""
    from .store import clean_artist, clean_title
    t, a = clean_title(track), clean_artist(artist)
    rec = get(t, a, album, duration) if duration else None    # /get needs the length; without it, search
    if rec and (rec.get('syncedLyrics') or rec.get('plainLyrics') or rec.get('instrumental')):
        return rec
    return best(search(t, a), duration) or rec
