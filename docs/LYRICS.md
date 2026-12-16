# Your own lyrics library

The Music page shows time-synced lyrics. They come from, in this order:

1. **the phone's own memory** (the last 200 songs it found synced lyrics for, and every song you synced on it);
2. **your lyrics library on the computer** (`tools/lyrics-server.py`, next to the PhoneBox agent): songs fetched for your playlists,
   `.lrc` files you imported, lyrics you synced on the phone, and everything it fetched for you before;
3. **LRCLIB** (lrclib.net), asked by the phone, or by the computer when the phone's network blocks it (what the computer gets is kept);
4. plain, not time-synced, lyrics from lyrics.ovh, which you can **sync yourself on the phone**.

The library is one SQLite file: `%LOCALAPPDATA%\PhoneBox\lyrics\library.sqlite`. It is yours; nothing about you is sent anywhere,
only song names, to lrclib.net. Needs Python 3.8+ on the computer (no packages). With the Python Install Manager (the Microsoft
Store's current Python) the command is `py` instead of `python` in everything below.

## The server

`start-phonebox.bat` starts it with the agent, and the phone starts it too when it needs it (the "Lyrics server" shortcut; run
`python tools/install-shortcuts.py` once). By hand:

```
python tools/lyrics-server.py
```

It answers LRCLIB's API on http://127.0.0.1:8766/api (`/get`, `/get/{id}`, `/search`), so a browser on the computer can check it:
http://127.0.0.1:8766/api/get?track_name=Coney%20Island&artist_name=Taylor%20Swift&duration=275

`--offline` never asks lrclib.net; `--lan` also answers other devices on your network (reading only).

**Port 8766 does not answer?** Run `python tools/lyrics-server.py --check`. It checks Python, the library folder, the port, an old relay
still holding its place, the agent, lrclib.net and the Spotify sign-in, and shows the last lines of `server.log` (next to the library).
Under `pythonw` (the shortcut, the .bat) the server has no window, so that log is where its errors go.

## Fetched ahead of time

While it runs, the server fetches lyrics before you need them (one lrclib.net request a second at most):

- **the next songs in Spotify's queue**, read from PhoneBox's own Spotify connection: no extra sign-in. That connection can see what is
  playing but the agent passes on only the current song and the queue (names, no lengths), not the playlist itself;
- with the lyrics sign-in below: **the whole playlist (or album, or Liked Songs) that is playing**, once per 6 hours;
- **the playlists you choose to keep filled at all times**, every 6 hours, so new songs added to them get lyrics too.

## Fill it from your playlists

Once: in https://developer.spotify.com/dashboard open the app whose Client ID is in PhoneBox's settings (or make one), and add the
Redirect URI `http://127.0.0.1:8767/callback`. Then:

```
python tools/lyrics-library.py spotify-login
python tools/lyrics-library.py choose                       # numbered list of your playlists: pick the ones to keep filled
python tools/lyrics-library.py choose --set "Road trip" liked
python tools/lyrics-library.py fetch --playlist "Road trip"  # a one-off fetch, without keeping it
```

The sign-in uses the same Client ID, but asks for read-only rights PhoneBox's own connection does not have: your playlists, Liked Songs,
and what is playing. Signed in before this version? Run `spotify-login` again so it can see the playing playlist. Each song is
asked for once, at most one request a second; songs lrclib.net does not have are not asked again for 14 days (`--retry` overrides).

Without the Spotify sign-in: export a playlist as CSV (for example with Exportify) or use Spotify's account-data download, then
`fetch --csv playlist.csv` or `fetch --export Playlist1.json`.

`missing --playlist "Road trip"` lists the songs that still have no synced lyrics: sync those on the phone.

## Sync a song yourself

On the Music page, open the lyrics. Under any lyrics there is **Sync these lyrics** (plain lyrics) or **Sync again** (synced ones with
bad timing). Play the song from the start (**Start over** does that), and tap **Tap** the moment each big line starts. **Undo** steps back
one line and jumps the song back a little. **Save** shows them at once, keeps them on the phone and sends them to the library on the
computer (if the server is not running, the phone keeps them and sends them later). Your syncs are always preferred over LRCLIB's.

## Other ways in and out

```
python tools/lyrics-library.py import-lrc "C:\Music\Lyrics"    # .lrc files: [ti:] [ar:] [length:] tags, or "Artist - Title.lrc"
python tools/lyrics-library.py export-lrc backup               # every synced song as an .lrc file
python tools/lyrics-library.py stats
python tools/lyrics-library.py find coney island
python tools/test-lyrics.py -v                                 # the tests (no internet needed)
```

## What is deliberately not here

- **No bulk copy of LRCLIB.** Its database dumps are tens of gigabytes, mostly songs you will never play; this fetches only your songs.
- **Nothing from Musixmatch.** Its lyrics are licensed from music publishers and its terms forbid copying them. The lyrics view and
  the sync editor here are PhoneBox's own take on the same ideas (see `replica/recon.md`).
- Lyrics are copyrighted by their publishers wherever they come from. This library is for your own devices; do not put it on the
  open internet (`--lan` is for your home network).
