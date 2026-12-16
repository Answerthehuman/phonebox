# Recon: a lyrics experience like Musixmatch's, for the PhoneBox Music page

Scope (agreed 2026-12-16): only the **lyrics view and the way synced lyrics are made**, built into PhoneBox's own Music page in PhoneBox's
own look. Not Musixmatch's catalogue, name, logo, colours, wording or code. Every lyric shown comes from your own library (lyrics you
synced, .lrc files you have) or from LRCLIB.

**Sources.** musixmatch.com cannot be reached from the machine this was written on, so this map is **from general knowledge of the
product, not checked against its pages**. Before going further, check it against Musixmatch's public help centre and store listing
(public pages only, at human speed; no scraping, no private API, as the replica-recon rules say).

## The slice

| Musixmatch does (from memory) | PhoneBox version | Status |
|---|---|---|
| Lyrics that follow the song, current line highlighted | already there (Patch 1), kept | done |
| Tap a line to jump the song there | already there, kept | done |
| Word-by-word highlight on songs with word timing | rich LRC `<mm:ss.xx>` word stamps, highlighted as sung | this patch |
| Full-screen lyrics, controls hidden | already there (tap the empty space) | done |
| Community sync: anyone can time a song's lines by tapping along | **Sync editor** on the phone: tap once at the start of each line | this patch |
| Contributions go to a shared database | saved to **your** lyrics library on the computer (no public posting) | this patch |
| Where the lyrics come from is shown | a small line under the lyrics: "your sync", "your library", "LRCLIB" | this patch |
| Translations | not planned: needs a translation service | skip |
| Lyrics cards to share | not planned | could |
| Fix timing of a synced song | "Sync again" on any song (redoes all lines) | this patch |

Out of scope: Musixmatch's licensed catalogue (that is their content, the same as "you cannot clone its catalogue"), their accounts,
ranks and points, and their brand.
