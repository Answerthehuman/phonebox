#!/usr/bin/env python3
"""
Fill and look after PhoneBox's lyrics library (the file the lyrics server answers from). Fetches lyrics only for the songs you
name: your Spotify playlists, a CSV, Spotify's data download, or .lrc files you have. lrclib.net is asked once per song, at most
one request per second; songs it does not have are not asked again for 14 days.

    python tools/lyrics-library.py spotify-login [--client-id ID]    # once; read-only rights, see tools/lyrics/playlists.py
    python tools/lyrics-library.py playlists                         # your playlists with their ids
    python tools/lyrics-library.py choose                            # pick the playlists whose lyrics are kept at all times
    python tools/lyrics-library.py choose --set "Road trip" liked    # the same without questions ("liked" = Liked Songs)
    python tools/lyrics-library.py fetch --playlist "Road trip" --playlist 37i9dQZF1DXcBWIGoYBM5M --liked
    python tools/lyrics-library.py fetch --all-playlists
    python tools/lyrics-library.py fetch --csv exportify.csv --export Playlist1.json
    python tools/lyrics-library.py import-lrc "C:\\Music\\Lyrics"        # .lrc files (tags, or "Artist - Title.lrc")
    python tools/lyrics-library.py export-lrc backup\\                 # every synced song as an .lrc file
    python tools/lyrics-library.py missing --playlist "Road trip"     # songs with no synced lyrics yet (sync them on the phone)
    python tools/lyrics-library.py stats
    python tools/lyrics-library.py find "coney island"

Standard library only (Python 3.8+).
"""
import argparse, json, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lyrics import playlists as pl  # noqa: E402
from lyrics.fill import export_lrc, fetch_songs, import_lrc  # noqa: E402
from lyrics.store import Library  # noqa: E402


def collect(a, sp=None):
    songs = []
    names = a.playlist or []
    if names or a.liked or a.all_playlists:
        sp = sp or pl.Spotify(a.client_id)
        mine = sp.playlists() if (a.all_playlists or any(not pl.playlist_id(n) for n in names)) else []
        ids = [p['id'] for p in mine] if a.all_playlists else []
        for n in names:
            pid = pl.playlist_id(n)
            if not pid:
                hit = [p for p in mine if p['name'].lower() == n.lower()] or [p for p in mine if n.lower() in p['name'].lower()]
                if not hit:
                    raise SystemExit(f'No playlist called "{n}". Run "playlists" to see the names.')
                pid = hit[0]['id']
            ids.append(pid)
        for pid in dict.fromkeys(ids):
            got = sp.playlist_songs(pid)
            print(f'playlist {pid}: {len(got)} songs')
            songs += got
        if a.liked:
            got = sp.liked_songs()
            print(f'Liked Songs: {len(got)} songs')
            songs += got
    for f in a.csv or []:
        songs += pl.songs_from_csv(f)
    for f in a.export or []:
        songs += pl.songs_from_export(f)
    return pl.dedupe(songs)


def add_sources(p):
    p.add_argument('--playlist', action='append', help='Spotify playlist: name, link or id (repeatable)')
    p.add_argument('--all-playlists', action='store_true')
    p.add_argument('--liked', action='store_true', help='your Liked Songs')
    p.add_argument('--csv', action='append', help='a CSV with title/artist/album/duration columns (Exportify works)')
    p.add_argument('--export', action='append', help="Spotify's data download: Playlist1.json or YourLibrary.json")
    p.add_argument('--client-id', help='your Spotify app Client ID (default: the one in PhoneBox settings)')


def main():
    ap = argparse.ArgumentParser(description='PhoneBox lyrics library')
    ap.add_argument('--db', help='library file (default: next to PhoneBox\'s data)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('spotify-login')
    s.add_argument('--client-id')
    s.add_argument('--no-browser', action='store_true')
    s = sub.add_parser('playlists')
    s.add_argument('--client-id')
    s = sub.add_parser('choose')
    s.add_argument('--client-id')
    s.add_argument('--set', nargs='*', metavar='PLAYLIST', help='names, links or ids; "liked" for Liked Songs; nothing clears the list')
    s.add_argument('--no-fetch', action='store_true', help='do not fetch their lyrics now (the server does it within 6 hours)')
    s = sub.add_parser('fetch')
    add_sources(s)
    s.add_argument('--retry', action='store_true', help='also ask again for songs not found in the last 14 days')
    s = sub.add_parser('missing')
    add_sources(s)
    s = sub.add_parser('import-lrc')
    s.add_argument('paths', nargs='+')
    s = sub.add_parser('export-lrc')
    s.add_argument('folder')
    sub.add_parser('stats')
    s = sub.add_parser('find')
    s.add_argument('words', nargs='+')
    a = ap.parse_args()

    if a.cmd == 'spotify-login':
        sp = pl.Spotify(a.client_id)
        sp.login(not a.no_browser)
        print('Signed in. Your playlists:')
        for p in sp.playlists():
            print(f"  {p['id']}  {p['name']}  ({p['tracks'] if p['tracks'] is not None else '?'} songs)")
        return
    if a.cmd == 'playlists':
        for p in pl.Spotify(a.client_id).playlists():
            print(f"{p['id']}  {p['name']}  ({p['tracks'] if p['tracks'] is not None else '?'} songs)")
        return
    if a.cmd == 'choose':
        sp = pl.Spotify(a.client_id)
        mine = sp.playlists()
        if a.set is not None:
            picked = []
            for n in a.set:
                if n.lower() in ('liked', 'liked songs'):
                    picked.append({'id': 'liked', 'name': 'Liked Songs'})
                    continue
                pid = pl.playlist_id(n)
                hit = [p for p in mine if p['id'] == pid] if pid else \
                    ([p for p in mine if p['name'].lower() == n.lower()] or [p for p in mine if n.lower() in p['name'].lower()])
                if not hit and not pid:
                    raise SystemExit(f'No playlist called "{n}". Run "playlists" to see the names.')
                picked.append({'id': hit[0]['id'] if hit else pid, 'name': hit[0]['name'] if hit else pid})
        else:
            now = {x['id'] for x in pl.watched()}
            print(' 0. Liked Songs' + ('  (kept)' if 'liked' in now else ''))
            for i, p in enumerate(mine, 1):
                print(f'{i:>2}. {p["name"]}  ({p["tracks"] if p["tracks"] is not None else "?"} songs)' + ('  (kept)' if p['id'] in now else ''))
            ans = input('Numbers of the playlists to keep filled at all times, separated by commas (Enter keeps the list as it is): ').strip()
            if not ans:
                return
            picked = []
            for x in ans.replace(' ', '').split(','):
                if x.isdigit() and int(x) == 0:
                    picked.append({'id': 'liked', 'name': 'Liked Songs'})
                elif x.isdigit() and 1 <= int(x) <= len(mine):
                    picked.append({'id': mine[int(x) - 1]['id'], 'name': mine[int(x) - 1]['name']})
        pl.set_watched(picked)
        print('Kept filled at all times: ' + (', '.join(p['name'] for p in picked) or 'nothing'))
        if picked and not a.no_fetch:
            lib = Library(a.db)
            songs = pl.dedupe([s for p in picked for s in pl.songs_of(sp, p['id'])])
            print(f'{len(songs)} songs. Fetching what the library does not have yet...')
            n = fetch_songs(lib, songs)
            print(f"Done. Already there: {n['had']}, new synced: {n['synced']}, plain only: {n['plain']}, not found: {n['none']}, failed: {n['failed']}")
        return
    lib = Library(a.db)
    if a.cmd == 'stats':
        print(json.dumps(lib.stats(), indent=2))
    elif a.cmd == 'find':
        for r in lib.search(' '.join(a.words), limit=15):
            kind = 'synced' if r['synced_lyrics'] else 'plain' if r['plain_lyrics'] else 'empty'
            print(f"{r['id']:>6}  {r['artist_name']} - {r['track_name']}  [{r['album_name']}]  {r['duration'] or '?'} s  {kind}, {r['source']}")
    elif a.cmd == 'import-lrc':
        import_lrc(lib, a.paths)
    elif a.cmd == 'export-lrc':
        export_lrc(lib, a.folder)
    elif a.cmd == 'missing':
        songs = collect(a)
        left = [x for x in songs if not lib.has_synced(x['title'], x['artist'], x['duration'])]
        for x in left:
            print(f"{x['artist']} - {x['title']}")
        print(f'{len(left)} of {len(songs)} songs have no synced lyrics yet.')
    elif a.cmd == 'fetch':
        songs = collect(a)
        if not songs:
            raise SystemExit('No songs: give --playlist, --all-playlists, --liked, --csv or --export.')
        print(f'{len(songs)} songs. Asking lrclib.net for the ones the library does not have (about 1 to 2 s each)...')
        n = fetch_songs(lib, songs, retry_days=0 if a.retry else 14)
        print(f"\nDone. Already in the library: {n['had']}, new synced: {n['synced']}, plain only: {n['plain']}, "
              f"not found: {n['none']}, skipped (not found recently): {n['skipped']}, failed: {n['failed']}")
        print(json.dumps(lib.stats(), indent=2))


if __name__ == '__main__':
    main()
