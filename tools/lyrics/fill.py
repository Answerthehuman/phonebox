"""Filling the library: lyrics for a list of songs from lrclib.net (one request per second at most), and .lrc files from disk."""
import re
from pathlib import Path

from . import upstream
from .store import build_lrc, parse_lrc


def fetch_songs(lib, songs, retry_days=14, log=print):
    """For each song not already synced in the library, ask LRCLIB once. Returns counts."""
    n = {'had': 0, 'synced': 0, 'plain': 0, 'none': 0, 'skipped': 0, 'failed': 0}
    for i, s in enumerate(songs, 1):
        title, artist, album, dur = s['title'], s['artist'], s.get('album'), s.get('duration')
        tag = f'[{i}/{len(songs)}] {artist} - {title}'
        if lib.has_synced(title, artist, dur):
            n['had'] += 1
            continue
        if lib.missed_recently(title, artist, dur, retry_days):
            n['skipped'] += 1
            continue
        try:
            rec = upstream.find(title, artist, album, dur)
        except upstream.Unreachable as e:
            n['failed'] += 1
            log(f'{tag}: lrclib.net unreachable ({e})')
            if n['failed'] >= 5 and n['failed'] == i - n['had'] - n['skipped']:
                log('Stopping: lrclib.net cannot be reached from this computer.')
                break
            continue
        if rec and rec.get('id') is not None and (rec.get('syncedLyrics') or rec.get('plainLyrics') or rec.get('instrumental')):
            lib.put(rec, 'lrclib', rec['id'])
            kind = 'synced' if rec.get('syncedLyrics') else 'plain'
            if kind == 'plain':
                lib.note_miss(title, artist, dur)       # no synced version yet: ask again in 14 days, not on every run
            n[kind] += 1
            log(f'{tag}: {kind}' + ('' if kind == 'synced' else ' only (sync it on the phone)'))
        else:
            lib.note_miss(title, artist, dur)
            n['none'] += 1
            log(f'{tag}: not found')
    return n


def import_lrc(lib, paths, log=print):
    files = []
    for p in map(Path, paths):
        files += sorted(p.rglob('*.lrc')) if p.is_dir() else [p]
    done = 0
    for f in files:
        text = f.read_text(encoding='utf-8-sig', errors='replace')
        tags, lines = parse_lrc(text)
        if not lines:
            log(f'{f.name}: no time stamps, skipped')
            continue
        title, artist = tags.get('ti'), tags.get('ar')
        if not title:                                   # "Artist - Title.lrc"
            m = re.match(r'(.+?)\s+-\s+(.+)$', f.stem)
            artist, title = (m.group(1), m.group(2)) if m else (artist or '', f.stem)
        body = '\n'.join(l for l in text.splitlines() if not re.match(r'^\[(ti|ar|al|length|by|re|ve|au|offset):', l.strip(), re.I))
        lib.put({'trackName': title, 'artistName': artist or '', 'albumName': tags.get('al', ''), 'duration': tags.get('length'),
                 'syncedLyrics': body.strip() + '\n'}, 'file')
        done += 1
    log(f'Imported {done} of {len(files)} .lrc files.')
    return done


def export_lrc(lib, folder, log=print):
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for r in lib.all_rows():
        if not r['synced_lyrics']:
            continue
        name = re.sub(r'[\\/:*?"<>|]+', '_', f"{r['artist_name']} - {r['track_name']}")[:150]
        head = [f"[ti:{r['track_name']}]", f"[ar:{r['artist_name']}]"]
        if r['album_name']:
            head.append(f"[al:{r['album_name']}]")
        if r['duration']:
            head.append('[length:%d:%02d]' % divmod(int(round(r['duration'])), 60))
        (out / f'{name} ({r["id"]}).lrc').write_text('\n'.join(head) + '\n' + r['synced_lyrics'], encoding='utf-8')
        n += 1
    log(f'Wrote {n} .lrc files to {out}')
    return n
