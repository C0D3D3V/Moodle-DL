"Prints how long database commits, small files and new processes take in each folder."

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def commits(folder: Path, synchronous: str) -> None:
    for number in range(100):
        connection = sqlite3.connect(folder / f'{synchronous}.db')
        connection.execute(f'PRAGMA synchronous = {synchronous}')
        with connection:
            connection.execute('CREATE TABLE IF NOT EXISTS numbers (number integer)')
            connection.execute('INSERT INTO numbers VALUES (?)', (number,))
        connection.close()


def small_files(folder: Path) -> None:
    for number in range(100):
        path = folder / f'{number}.txt'
        path.write_text('text', encoding='utf-8')
        path.unlink()


def report(name: str, count: int, function, *args) -> None:
    started = time.perf_counter()
    function(*args)
    print(f'{name}: {(time.perf_counter() - started) * 1000 / count:.1f} ms each', flush=True)


print('cores:', os.cpu_count())
for parent in sys.argv[1:]:
    with tempfile.TemporaryDirectory(dir=parent) as name:
        folder = Path(name)
        print(folder)
        report('commit, synchronous FULL', 100, commits, folder, 'FULL')
        report('commit, synchronous OFF', 100, commits, folder, 'OFF')
        report('small file', 100, small_files, folder)
for code in ('pass', 'import moodle_dl.main'):
    report(f'process with "{code}"', 1, subprocess.run, [sys.executable, '-c', code])
    report('again', 1, subprocess.run, [sys.executable, '-c', code])
