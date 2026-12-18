"""Back up the database, uploaded photos and private payment evidence into one verified .tar.gz.

    python manage.py backup_db                 # writes to BACKUP_DIR, keeps the newest BACKUP_KEEP archives
    python manage.py backup_db --verify FILE   # check an existing archive is readable and complete

SQLite uses the online backup API (safe while the site is running). PostgreSQL uses pg_dump (must be installed).
The archive contains personal data: store it off the server, encrypt it, and restrict access.
"""
import hashlib
import io
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import zlib
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

PREFIX = "kittys-backup-"


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Command(BaseCommand):
    help = "Create (or --verify) a backup archive of the database and uploaded files"

    def add_arguments(self, parser):
        parser.add_argument("--out", help="Directory for the archive (default BACKUP_DIR)")
        parser.add_argument("--keep", type=int, help="How many archives to keep (default BACKUP_KEEP)")
        parser.add_argument("--no-files", action="store_true", help="Database only")
        parser.add_argument("--verify", metavar="ARCHIVE", help="Verify an existing archive and exit")

    def handle(self, *args, **opts):
        if opts["verify"]:
            info = self.verify(Path(opts["verify"]))
            self.stdout.write(self.style.SUCCESS(f"OK: {info}"))
            return
        out = Path(opts["out"] or settings.BACKUP_DIR)
        out.mkdir(parents=True, exist_ok=True)
        keep = opts["keep"] or settings.BACKUP_KEEP
        engine = connection.vendor
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db_file = self._dump(engine, tmp)
            manifest = [f"created={timezone.now().isoformat()}", f"engine={engine}", f"db_file={db_file.name}",
                        f"db_sha256={_sha256(db_file)}"]
            stamp = timezone.localtime().strftime("%Y%m%d-%H%M%S")
            archive, n = out / f"{PREFIX}{stamp}.tar.gz", 1
            while archive.exists():
                archive, n = out / f"{PREFIX}{stamp}-{n}.tar.gz", n + 1
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(db_file, arcname=db_file.name)
                if not opts["no_files"]:
                    for folder in ("MEDIA_ROOT", "PRIVATE_MEDIA_ROOT"):
                        root = Path(getattr(settings, folder))
                        if root.exists():
                            tar.add(root, arcname=root.name)
                            manifest.append(f"{root.name}_files={sum(1 for p in root.rglob('*') if p.is_file())}")
                data = ("\n".join(manifest) + "\n").encode()
                info = tarfile.TarInfo("MANIFEST.txt"); info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        os.chmod(archive, 0o600)
        self.verify(archive)  # a backup you have not read back is not a backup
        pruned = self._prune(out, keep)
        self.stdout.write(self.style.SUCCESS(f"Backup written and verified: {archive} ({archive.stat().st_size / 1024:.0f} KB). Removed {pruned} old archive(s)."))

    # -- database dump ---------------------------------------------------------
    def _dump(self, engine, tmp):
        cfg = connection.settings_dict
        if engine == "sqlite":
            dest = tmp / "database.sqlite3"
            src = sqlite3.connect(str(cfg["NAME"]))
            dst = sqlite3.connect(str(dest))
            with dst:
                src.backup(dst)
            src.close(); dst.close()
            return dest
        if engine == "postgresql":
            if not shutil.which("pg_dump"):
                raise CommandError("pg_dump was not found. Install the PostgreSQL client tools (see docs/DEPLOYMENT.md).")
            dest = tmp / "database.dump"
            env = dict(os.environ, PGPASSWORD=str(cfg.get("PASSWORD") or ""))
            cmd = ["pg_dump", "-Fc", "-h", str(cfg.get("HOST") or "localhost"), "-p", str(cfg.get("PORT") or 5432),
                   "-U", str(cfg["USER"]), "-f", str(dest), str(cfg["NAME"])]
            r = subprocess.run(cmd, env=env, capture_output=True, text=True)
            if r.returncode != 0:
                raise CommandError(f"pg_dump failed: {r.stderr.strip()[:300]}")
            return dest
        raise CommandError(f"Backups are not supported for database engine '{engine}'.")

    # -- verification ----------------------------------------------------------
    def verify(self, archive):
        if not archive.exists():
            raise CommandError(f"{archive} does not exist")
        with tempfile.TemporaryDirectory() as tmp:
            try:
                with tarfile.open(archive, "r:gz") as tar:
                    names = tar.getnames()
                    if "MANIFEST.txt" not in names:
                        raise CommandError("Archive has no MANIFEST.txt")
                    tar.extractall(tmp, members=[m for m in tar.getmembers() if m.name in ("MANIFEST.txt", "database.sqlite3", "database.dump")], filter="data")
            except (tarfile.TarError, EOFError, OSError, zlib.error) as e:
                raise CommandError(f"Archive is corrupt or unreadable: {e}")
            manifest = dict(line.split("=", 1) for line in (Path(tmp) / "MANIFEST.txt").read_text().splitlines() if "=" in line)
            db = Path(tmp) / manifest["db_file"]
            if not db.exists():
                raise CommandError("Database file missing from archive")
            if _sha256(db) != manifest["db_sha256"]:
                raise CommandError("Database checksum mismatch")
            if manifest["engine"] == "sqlite":
                con = sqlite3.connect(str(db))
                try:
                    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise CommandError("SQLite integrity check failed")
                    tables = con.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
                finally:
                    con.close()
                return f"{archive.name}: sqlite database intact, {tables} tables"
            if shutil.which("pg_restore"):
                r = subprocess.run(["pg_restore", "--list", str(db)], capture_output=True, text=True)
                if r.returncode != 0:
                    raise CommandError("pg_restore could not read the dump")
            return f"{archive.name}: postgres dump present and checksum matches"

    def _prune(self, out, keep):
        files = sorted(out.glob(f"{PREFIX}*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[keep:]:
            old.unlink()
        return max(0, len(files) - keep)
