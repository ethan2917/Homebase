#!/usr/bin/env python3
"""Copy the Wallos database for the Money tab. Uses SQLite's backup API, so
changes still sitting in Wallos's write-ahead log are included."""
import os
import sqlite3
import sys

home = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~")
data = sys.argv[2] if len(sys.argv) > 2 else os.path.join(home, "homebase", "data")
src_path = f"{home}/wallos/db/wallos.db"
dst_path = os.path.join(data, "wallos.db")
tmp = dst_path + ".tmp"
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
dst = sqlite3.connect(tmp)
src.backup(dst)
dst.close()
src.close()
os.replace(tmp, dst_path)
