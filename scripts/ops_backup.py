"""Consistent SQLite backup, including committed WAL data. Never overwrite a backup."""
import argparse
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def backup(source, directory):
    source, directory = Path(source).resolve(), Path(directory).resolve()
    if not source.is_file():
        raise ValueError('Database does not exist')
    directory.mkdir(parents=True,exist_ok=True)
    target = directory / (source.stem+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.db')
    with target.open('xb'):
        pass
    try:
        with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(target) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Backup integrity check failed')
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return target


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',required=True)
    parser.add_argument('--directory',required=True)
    args=parser.parse_args()
    print(backup(args.database,args.directory))
