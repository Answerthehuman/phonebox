#!/usr/bin/env python3
"""
Kept under its old name because the phone starts it through the "pb-lyrics-relay" shortcut. It now runs the full lyrics server
(tools/lyrics-server.py): the phone's requests are answered from your lyrics library first and from lrclib.net after that, and
lyrics you sync on the phone are saved. Same arguments as tools/lyrics-server.py.
"""
import os, runpy, sys
sys.dont_write_bytecode = True
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lyrics-server.py'), run_name='__main__')
