"""Observe committed SQLite writes on a separate read-only connection."""
from pathlib import Path
import sqlite3


class DatabaseWatcher:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.conn = None
        self.identity = None
        self.generation = 0

    def version(self):
        stat = self.path.stat()
        identity = (stat.st_dev, stat.st_ino)
        if self.conn is None or self.identity != identity:
            self.close()
            self.conn = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=0.1)
            self.identity = identity
            self.generation += 1
        # data_version is comparable only on the same connection. No active
        # read transaction is kept, so WAL checkpoints are not prevented.
        version = self.conn.execute('PRAGMA data_version').fetchone()[0]
        return self.generation, version

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None
