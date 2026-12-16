"""
The lyrics library: one SQLite file of songs with time-synced (LRC) and plain lyrics, shaped like LRCLIB's records so the
Music page can use it in place of lrclib.net. Standard library only.

Where it lives: %LOCALAPPDATA%\\PhoneBox\\lyrics\\library.sqlite on Windows, ~/.local/share/phonebox/lyrics/ elsewhere;
PHONEBOX_LYRICS_DIR overrides the folder.

Sources kept apart in the `source` column:
    lrclib   fetched from lrclib.net (source_id = LRCLIB's id, so a second fetch updates instead of duplicating)
    user     synced by you on the phone (the sync editor); always preferred over the others
    file     imported from .lrc files
"""
import os, re, sqlite3, threading, time, unicodedata
from pathlib import Path

SOURCES = ('user', 'lrclib', 'file')
_RANK = {'user': 0, 'file': 1, 'lrclib': 2}


def data_dir():
    if os.environ.get('PHONEBOX_LYRICS_DIR'):
        d = Path(os.environ['PHONEBOX_LYRICS_DIR'])
    elif os.name == 'nt':
        d = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'PhoneBox' / 'lyrics'
    else:
        d = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share')) / 'phonebox' / 'lyrics'
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------------ names
# The same cleaning as the Music page (cleanTitle / cleanArtist in widgets/music.js), then a matching key on top:
# lower case, accents dropped, punctuation and "the" ignored.
_T1 = re.compile(r'\s*[(\[][^)\]]*(feat|ft\.|remaster|live|version|edit|mix|official|video|audio|lyrics?)[^)\]]*[)\]]', re.I)
_T2 = re.compile(r'\s+-\s+(.*(remaster|live|version|edit|mix|mono|stereo).*)$', re.I)
_A1 = re.compile(r'\s*(?:,|&|;|\bfeat\.?|\bft\.?|\bx\b)\s*', re.I)


def clean_title(s):
    return _T2.sub('', _T1.sub('', str(s or ''))).strip()


def clean_artist(s):
    return _A1.split(str(s or ''))[0].strip()


def _fold(s):
    s = unicodedata.normalize('NFKD', s.lower())
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = s.replace('&', ' and ')
    s = re.sub(r"[’'`]", '', s)
    s = re.sub(r'[^\w]+', ' ', s, flags=re.U).strip()
    return re.sub(r'^the\s+', '', s)


def title_key(s):
    return _fold(clean_title(s))


def artist_key(s):
    return _fold(clean_artist(s))


# ------------------------------------------------------------------ LRC
STAMP = re.compile(r'\[(\d+):(\d+(?:[.:]\d+)?)\]')
WORD = re.compile(r'<\d+:\d+(?:[.:]\d+)?>')
TAG = re.compile(r'^\[(ti|ar|al|length|by|offset|re|ve|au):([^\]]*)\]\s*$', re.I)


def _secs(mm, ss):
    return int(mm) * 60 + float(ss.replace(':', '.'))


def parse_lrc(text):
    """-> (tags, lines): tags like {'ti': 'Song', 'length': 275.0}, lines [(seconds, text)] sorted, text without word stamps."""
    tags, lines = {}, []
    for raw in str(text or '').splitlines():
        raw = raw.strip()
        m = TAG.match(raw)
        if m:
            k, v = m.group(1).lower(), m.group(2).strip()
            if k == 'length':
                p = re.match(r'(?:(\d+):)?(\d+(?:\.\d+)?)', v)
                tags[k] = (int(p.group(1) or 0) * 60 + float(p.group(2))) if p else None
            elif k == 'offset':
                try:
                    tags[k] = int(v) / 1000.0
                except ValueError:
                    pass
            else:
                tags[k] = v
            continue
        stamps = STAMP.findall(raw)
        if not stamps:
            continue
        words = re.sub(r'\s+', ' ', WORD.sub('', STAMP.sub('', raw))).strip()
        for mm, ss in stamps:
            lines.append((_secs(mm, ss), words))
    off = tags.get('offset') or 0
    lines = sorted(((max(0.0, t + off), w) for t, w in lines), key=lambda x: x[0])
    return tags, lines


def has_word_sync(synced):
    return bool(synced and WORD.search(synced))


def plain_from_synced(synced):
    _, lines = parse_lrc(synced)
    return '\n'.join(w for _, w in lines).strip() or None


def fmt_stamp(sec):
    sec = max(0.0, float(sec))
    m, s = divmod(sec, 60)
    return '[%02d:%05.2f]' % (int(m), s)


def build_lrc(lines):
    """[(seconds, text)] -> LRC text."""
    return '\n'.join(fmt_stamp(t) + ' ' + (w or '') for t, w in lines).rstrip() + '\n'


# ------------------------------------------------------------------ the store
SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
  id            INTEGER PRIMARY KEY,
  track_name    TEXT NOT NULL,
  artist_name   TEXT NOT NULL,
  album_name    TEXT NOT NULL DEFAULT '',
  duration      REAL,
  instrumental  INTEGER NOT NULL DEFAULT 0,
  plain_lyrics  TEXT,
  synced_lyrics TEXT,
  has_word_sync INTEGER NOT NULL DEFAULT 0,
  source        TEXT NOT NULL CHECK (source IN ('user','lrclib','file')),
  source_id     TEXT,
  track_key     TEXT NOT NULL,
  artist_key    TEXT NOT NULL,
  created_at    REAL NOT NULL,
  updated_at    REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS tracks_source ON tracks(source, source_id) WHERE source_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS tracks_keys ON tracks(track_key, artist_key, duration);
-- FTS
CREATE VIRTUAL TABLE IF NOT EXISTS tracks_fts USING fts5(track_name, artist_name, album_name, content='tracks', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS tracks_ai AFTER INSERT ON tracks BEGIN
  INSERT INTO tracks_fts(rowid, track_name, artist_name, album_name) VALUES (new.id, new.track_name, new.artist_name, new.album_name);
END;
CREATE TRIGGER IF NOT EXISTS tracks_ad AFTER DELETE ON tracks BEGIN
  INSERT INTO tracks_fts(tracks_fts, rowid, track_name, artist_name, album_name) VALUES ('delete', old.id, old.track_name, old.artist_name, old.album_name);
END;
CREATE TRIGGER IF NOT EXISTS tracks_au AFTER UPDATE ON tracks BEGIN
  INSERT INTO tracks_fts(tracks_fts, rowid, track_name, artist_name, album_name) VALUES ('delete', old.id, old.track_name, old.artist_name, old.album_name);
  INSERT INTO tracks_fts(rowid, track_name, artist_name, album_name) VALUES (new.id, new.track_name, new.artist_name, new.album_name);
END;
-- songs looked up upstream with nothing found, so a playlist import does not ask again every run
CREATE TABLE IF NOT EXISTS misses (
  track_key  TEXT NOT NULL,
  artist_key TEXT NOT NULL,
  duration   INTEGER NOT NULL,
  checked_at REAL NOT NULL,
  PRIMARY KEY (track_key, artist_key, duration)
);
"""

GET_TOLERANCE = 2.0      # seconds, as LRCLIB's get
DUP_TOLERANCE = 1.0      # two records of the same song closer than this are one


class Library:
    def __init__(self, path=None):
        self.path = str(path or (data_dir() / 'library.sqlite'))
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute('PRAGMA journal_mode=WAL')
            base, fts = SCHEMA.split('-- FTS\n', 1)
            fts, rest = fts.split('-- songs looked up', 1)
            self._db.executescript(base + '-- songs looked up' + rest)
            try:                                      # full-text search; some Python builds have SQLite without FTS5
                self._db.executescript(fts)
                self.fts = True
            except sqlite3.OperationalError:
                self.fts = False

    def close(self):
        self._db.close()

    def _q(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ---- reading
    @staticmethod
    def record(row):
        """A row -> LRCLIB's JSON shape (plus `source`, which LRCLIB clients ignore)."""
        if row is None:
            return None
        return {
            'id': row['id'], 'name': row['track_name'], 'trackName': row['track_name'], 'artistName': row['artist_name'],
            'albumName': row['album_name'], 'duration': row['duration'], 'instrumental': bool(row['instrumental']),
            'plainLyrics': row['plain_lyrics'], 'syncedLyrics': row['synced_lyrics'], 'hasWordSync': bool(row['has_word_sync']),
            'source': row['source'],
        }

    def by_id(self, rid):
        rows = self._q('SELECT * FROM tracks WHERE id = ?', (rid,))
        return rows[0] if rows else None

    def candidates(self, track, artist, duration=None, tolerance=GET_TOLERANCE):
        tk, ak = title_key(track), artist_key(artist)
        if not tk:
            return []
        rows = self._q('SELECT * FROM tracks WHERE track_key = ? AND (? = \'\' OR artist_key = ?)', (tk, ak, ak))
        if duration:
            rows = [r for r in rows if r['duration'] is None or abs(r['duration'] - float(duration)) <= tolerance]
        return rows

    def get(self, track, artist, album=None, duration=None):
        """The best record for a playing song, or None. Your own syncs first, then synced over plain, same album, closest length."""
        rows = self.candidates(track, artist, duration)
        if not rows:
            return None
        alb = _fold(album or '')

        def score(r):
            return (_RANK.get(r['source'], 9), 0 if r['synced_lyrics'] else (1 if r['plain_lyrics'] else 2),
                    0 if alb and _fold(r['album_name']) == alb else 1,
                    abs((r['duration'] or 0) - float(duration)) if duration and r['duration'] else 0)
        return min(rows, key=score)

    def search(self, q=None, track=None, artist=None, album=None, limit=20):
        words = ' '.join(x for x in (q, track, artist, album) if x)
        toks = re.findall(r'\w+', unicodedata.normalize('NFKC', words), flags=re.U)
        if not toks:
            return []
        if self.fts:
            match = ' '.join('"%s"*' % t.replace('"', '') for t in toks[:12])
            rows = self._q('SELECT t.* FROM tracks_fts f JOIN tracks t ON t.id = f.rowid WHERE tracks_fts MATCH ? ORDER BY bm25(tracks_fts) LIMIT ?',
                           (match, max(limit * 3, 30)))
        else:                                         # no FTS5: every word must appear in the title, artist or album keys
            keys = [_fold(t) for t in toks[:6] if _fold(t)]
            where = ' AND '.join(["(track_key || ' ' || artist_key || ' ' || lower(album_name)) LIKE ?"] * len(keys)) or '1'
            rows = self._q(f'SELECT * FROM tracks WHERE {where} LIMIT ?', (*('%' + k + '%' for k in keys), max(limit * 3, 30)))
        if track:
            tk = title_key(track)
            rows = [r for r in rows if r['track_key'] == tk] or rows
        if artist:
            ak = artist_key(artist)
            rows = [r for r in rows if r['artist_key'] == ak] or rows
        rows.sort(key=lambda r: (0 if r['synced_lyrics'] else 1, _RANK.get(r['source'], 9)))
        return rows[:limit]

    def has_synced(self, track, artist, duration=None):
        return any(r['synced_lyrics'] for r in self.candidates(track, artist, duration))

    def stats(self):
        r = self._q("""SELECT count(*) n, sum(synced_lyrics IS NOT NULL) synced, sum(synced_lyrics IS NULL AND plain_lyrics IS NOT NULL) plain,
                       sum(has_word_sync) words, sum(source='user') mine FROM tracks""")[0]
        return {'fullTextSearch': self.fts, 'tracks': r['n'], 'synced': r['synced'] or 0, 'plainOnly': r['plain'] or 0, 'wordSynced': r['words'] or 0,
                'syncedByYou': r['mine'] or 0, 'misses': self._q('SELECT count(*) FROM misses')[0][0], 'file': self.path}

    # ---- writing
    def put(self, rec, source, source_id=None):
        """Store an LRCLIB-shaped record. Returns the row id. Same source + source_id updates; your own syncs and .lrc
        imports replace an earlier one of the same song and length."""
        if source not in SOURCES:
            raise ValueError('source')
        track = (rec.get('trackName') or rec.get('name') or '').strip()
        artist = (rec.get('artistName') or '').strip()
        if not track:
            raise ValueError('trackName is required')
        synced = rec.get('syncedLyrics') or None
        if synced and not parse_lrc(synced)[1]:
            raise ValueError('syncedLyrics has no time stamps')
        plain = rec.get('plainLyrics') or (plain_from_synced(synced) if synced else None)
        dur = rec.get('duration')
        dur = float(dur) if dur not in (None, '') else None
        now = time.time()
        vals = dict(track_name=track, artist_name=artist, album_name=(rec.get('albumName') or '').strip(), duration=dur,
                    instrumental=int(bool(rec.get('instrumental'))), plain_lyrics=plain, synced_lyrics=synced,
                    has_word_sync=int(has_word_sync(synced)), source=source, source_id=None if source_id is None else str(source_id),
                    track_key=title_key(track), artist_key=artist_key(artist), updated_at=now)
        with self._lock:
            old = None
            if source_id is not None:
                rows = self._q('SELECT id FROM tracks WHERE source = ? AND source_id = ?', (source, str(source_id)))
                old = rows[0]['id'] if rows else None
            if old is None and source in ('user', 'file'):
                for r in self.candidates(track, artist, dur, DUP_TOLERANCE):
                    if r['source'] == source:
                        old = r['id']
                        break
            if old is None:
                vals['created_at'] = now
                cols = ', '.join(vals)
                cur = self._db.execute(f'INSERT INTO tracks ({cols}) VALUES ({", ".join("?" * len(vals))})', tuple(vals.values()))
                rid = cur.lastrowid
            else:
                sets = ', '.join(f'{k} = ?' for k in vals)
                self._db.execute(f'UPDATE tracks SET {sets} WHERE id = ?', (*vals.values(), old))
                rid = old
            if synced or plain:
                self._db.execute('DELETE FROM misses WHERE track_key = ? AND artist_key = ?', (vals['track_key'], vals['artist_key']))
        return rid

    def delete(self, rid):
        with self._lock:
            self._db.execute('DELETE FROM tracks WHERE id = ?', (rid,))

    def note_miss(self, track, artist, duration):
        with self._lock:
            self._db.execute('INSERT OR REPLACE INTO misses VALUES (?, ?, ?, ?)',
                             (title_key(track), artist_key(artist), int(round(float(duration or 0))), time.time()))

    def missed_recently(self, track, artist, duration, days=14):
        rows = self._q('SELECT checked_at FROM misses WHERE track_key = ? AND artist_key = ? AND abs(duration - ?) <= 2',
                       (title_key(track), artist_key(artist), int(round(float(duration or 0)))))
        return any(time.time() - r['checked_at'] < days * 86400 for r in rows)

    def all_rows(self):
        return self._q('SELECT * FROM tracks ORDER BY artist_key, track_key')
