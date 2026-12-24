"""Run: python3 -m examples.v11_db_pool"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from vanta.db_pool import SQLiteReadPool


def main():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "demo.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE stock(sku TEXT PRIMARY KEY, units INTEGER)")
            db.executemany("INSERT INTO stock VALUES (?, ?)", [("A", 11), ("B", 23)])
            db.commit()
        # Bootstrap is trusted host code. Requests supply only names and values.
        with SQLiteReadPool(path, capacity=2, max_waiters=8) as pool:
            pool.register_read("stock", "SELECT units FROM stock WHERE sku = ?",
                               (str,), (("units", int),))
            pool.seal()
            with ThreadPoolExecutor(max_workers=4) as workers:
                print(list(workers.map(lambda sku: pool.read("stock", [sku]),
                                       ("A", "B", "A", "B"))))
            print(pool.stats())


if __name__ == "__main__":
    main()
