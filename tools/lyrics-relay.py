#!/usr/bin/env python3
"""
Lets the phone get time-synced lyrics through THIS computer's internet connection when the phone itself cannot reach LRCLIB
(lrclib.net, the free service the Music page uses for synced lyrics): some Wi-Fi networks block it.

    python tools/lyrics-relay.py        # normally started by the phone (the "pb-lyrics-relay" shortcut); exits after 20 idle minutes

How: the phone puts a request into the agent's webhook store (key "lyrics-req"), this script fetches it and writes the answer back
(key "lyrics-res-<id>"). It only ever fetches https://lrclib.net/api/get and /api/search URLs, nothing else, and only the song title, artist,
album and length travel. Standard library only; the computer's own proxy settings are used.
"""
import json, socket, sys, time, urllib.error, urllib.parse, urllib.request

AGENT = 'http://127.0.0.1:8765'
LOCK_PORT = 25598
ALLOWED = ('https://lrclib.net/api/get?', 'https://lrclib.net/api/search?')
IDLE_EXIT = 1200


def agent(method, path, body=None):
    req = urllib.request.Request(AGENT + path, method=method, data=body if body is not None else (b'' if method == 'POST' else None),
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode('utf-8') or 'null')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def fetch(url):
    if not url.startswith(ALLOWED):
        return {'status': 400, 'body': ''}
    req = urllib.request.Request(url, headers={'User-Agent': 'PhoneBox lyrics relay (https://github.com/Answerthehuman/phonebox)'})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            text = r.read().decode('utf-8', 'replace')
            status = r.status
    except urllib.error.HTTPError as e:
        return {'status': e.code, 'body': ''}
    except Exception:
        return {'status': 502, 'body': ''}
    if '/api/search?' in url:                      # the webhook store holds 64 KB per value: keep the best few hits
        try:
            text = json.dumps(sorted(json.loads(text), key=lambda r: 0 if r.get('syncedLyrics') else 1)[:4])
        except ValueError:
            pass
    return {'status': status, 'body': text}


def main():
    lock = socket.socket()
    try:
        lock.bind(('127.0.0.1', LOCK_PORT))
    except OSError:
        return                                     # already running
    seen, idle_since = None, time.time()
    while time.time() - idle_since < IDLE_EXIT:
        try:
            item = agent('GET', '/api/push/lyrics-req')
        except OSError:
            time.sleep(3)
            continue
        data = (item or {}).get('data') if item else None
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                data = None
        if isinstance(data, dict) and data.get('id') and data['id'] != seen:
            seen = data['id']
            idle_since = time.time()
            res = fetch(str(data.get('url', '')))
            try:
                agent('POST', f'/api/push/lyrics-res-{seen}?ttl=60', json.dumps(res).encode('utf-8'))
            except (OSError, ValueError):
                pass
        time.sleep(0.5)


if __name__ == '__main__':
    main()
