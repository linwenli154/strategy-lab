"""Short-lived, encrypted workspace snapshots on a single application host.

The caller supplies a high-entropy visitor credential, never a project ID.
The store keeps neither the credential nor a copy of the encryption key.
"""
from contextlib import closing, contextmanager, ExitStack
from dataclasses import dataclass, field
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import struct
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


MAX_WORKSPACE_BYTES = 64 * 1024 * 1024
MAX_JOB_BYTES = 32 * 1024 * 1024
MAX_RESTART_BYTES = 64 * 1024
_INT_MAX = 2**63 - 1
_NONCE_SIZE = 12
_CONFLICT = '项目已变更、删除或过期，未覆盖已有记录。'


class StoreError(Exception):
    """Public-safe storage failure."""


class ConflictError(StoreError):
    """A prior snapshot changed or its immutable deadline elapsed."""


@dataclass(frozen=True, slots=True)
class Record:
    revision: int
    expires_at: int
    payload: bytes = field(repr=False)


def _owner(token: str) -> bytes:
    if type(token) is not str or not re.fullmatch('[a-f0-9]{64}', token):
        raise StoreError('访客凭据无效。')
    return hashlib.sha256(b'StrategyLab/visitor/owner/v1\0' + bytes.fromhex(token)).digest()


def _cipher(token: str) -> AESGCM:
    key = hashlib.sha256(b'StrategyLab/visitor/key/v1\0' + bytes.fromhex(token)).digest()
    return AESGCM(key)


def _aad(owner: bytes, revision: int, expires_at: int) -> bytes:
    return b'StrategyLab/snapshot/v1\0' + owner + struct.pack('>QQ', revision, expires_at)


def _job_marker(owner: bytes, generation: str) -> bytes:
    if type(generation) is not str or not re.fullmatch('[a-f0-9]{32}', generation):
        raise StoreError('任务编号无效。')
    return hashlib.sha256(b'StrategyLab/job/id/v1\0' + owner + bytes.fromhex(generation)).digest()


def _job_cipher(token: str) -> AESGCM:
    key = hashlib.sha256(b'StrategyLab/job/key/v1\0' + bytes.fromhex(token)).digest()
    return AESGCM(key)


def _job_aad(owner: bytes, marker: bytes, expires_at: int) -> bytes:
    # A visitor editing a note must not invalidate an independent worker's data.
    return b'StrategyLab/job/snapshot/v1\0' + owner + marker + struct.pack('>Q', expires_at)


def _integer(value, minimum=1):
    return type(value) is int and minimum <= value <= _INT_MAX


class VisitorStore:
    def __init__(self, path: Path, *, clock=time.time):
        self.path = Path(path).absolute()
        self.clock = clock
        try:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            self._check_directory()
            # Precreate with restricted access before SQLite opens the file.
            flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(self.path, flags, 0o600)
            try:
                self._check_file(os.fstat(fd))
                if stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                    os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
        except OSError:
            raise StoreError('无法创建访客存储。') from None
        with self._connection(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS workspaces (
                    owner BLOB PRIMARY KEY NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision > 0),
                    expires_at INTEGER NOT NULL CHECK (expires_at > 0),
                    sealed BLOB
                )
            """)
            db.execute('CREATE INDEX IF NOT EXISTS workspace_expiry ON workspaces(expires_at)')
            # Keep only one checkpoint per owner. Spent generation hashes stop
            # duplicate starts even after a worker has been replaced or dropped.
            db.execute("""
                CREATE TABLE IF NOT EXISTS job_generations (
                    owner BLOB NOT NULL REFERENCES workspaces(owner) ON DELETE CASCADE,
                    marker BLOB NOT NULL,
                    PRIMARY KEY(owner, marker)
                ) WITHOUT ROWID
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    owner BLOB PRIMARY KEY NOT NULL,
                    marker BLOB NOT NULL,
                    sealed BLOB NOT NULL,
                    restart_proof BLOB,
                    frozen INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(owner, marker) REFERENCES job_generations(owner, marker)
                        ON DELETE CASCADE
                )
            """)
            columns = {row[1] for row in db.execute('PRAGMA table_info(jobs)')}
            if 'restart_proof' not in columns:
                # Older checkpoints lack any authority for unattended recovery.
                db.execute('ALTER TABLE jobs ADD COLUMN restart_proof BLOB')
            if 'frozen' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN frozen INTEGER NOT NULL DEFAULT 0')
            db.execute('DELETE FROM workspaces WHERE expires_at <= ?', (self._now(),))

    def _now(self):
        return int(self.clock())

    def _check_directory(self):
        directory = self.path.parent.lstat()
        if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid()
                or directory.st_mode & 0o022):
            raise StoreError('请使用当前用户独占写入的访客存储目录。')

    @staticmethod
    def _check_file(info):
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise StoreError('访客存储文件路径无效。')

    @contextmanager
    def _connection(self, *, write=False):
        try:
            self._check_directory()
            info = self.path.lstat()
            self._check_file(info)
            if info.st_mode & 0o077:
                raise StoreError('访客存储权限已变化。')
            # Avoid silently recreating a lost database on an update.
            with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True,
                                         timeout=4, isolation_level=None)) as db:
                db.execute('PRAGMA trusted_schema = OFF')
                db.execute('PRAGMA secure_delete = ON')
                db.execute('PRAGMA foreign_keys = ON')
                if write:
                    db.execute('BEGIN IMMEDIATE')
                yield db
                if write:
                    db.commit()
        except (OSError, sqlite3.Error):
            raise StoreError('访客存储暂时不可用，请稍后重试。') from None

    def _read(self, owner: bytes, *, metadata_only=False):
        columns = 'revision, expires_at' if metadata_only else 'revision, expires_at, sealed'
        with self._connection() as db:
            row = db.execute(f'SELECT {columns} FROM workspaces WHERE owner=? AND sealed IS NOT NULL',
                             (owner,)).fetchone()
        if row is None:
            return None
        if not _integer(row[0]) or not _integer(row[1]):
            raise StoreError('访客存储记录无效。')
        if row[1] <= self._now():
            self.purge_expired()
            return None
        return row

    def revision(self, token: str) -> int | None:
        """Check liveness and version without fetching the encrypted payload."""
        row = self._read(_owner(token), metadata_only=True)
        return row[0] if row else None

    def load(self, token: str) -> Record | None:
        owner = _owner(token)
        row = self._read(owner)
        if row is None:
            return None
        revision, expires_at, sealed = row
        if type(sealed) is not bytes or not 28 <= len(sealed) <= MAX_WORKSPACE_BYTES + 28:
            raise StoreError('访客存储记录无效。')
        try:
            payload = _cipher(token).decrypt(sealed[:_NONCE_SIZE], sealed[_NONCE_SIZE:],
                                             _aad(owner, revision, expires_at))
        except InvalidTag:
            raise StoreError('访客存储记录未通过完整性检查。') from None
        if expires_at <= self._now():
            self.purge_expired()
            return None
        return Record(revision, expires_at, payload)

    def save(self, token: str, payload: bytes, *, expected_revision: int, expires_at: int) -> Record:
        owner = _owner(token)
        if (not _integer(expected_revision, 0) or expected_revision == _INT_MAX
                or not _integer(expires_at, 0) or type(payload) is not bytes):
            raise StoreError('访客保存参数无效。')
        if len(payload) > MAX_WORKSPACE_BYTES:
            raise StoreError('访客项目总量超过 64 MiB，未保存本次更改。')
        revision = expected_revision + 1
        nonce = secrets.token_bytes(_NONCE_SIZE)
        sealed = nonce + _cipher(token).encrypt(nonce, payload, _aad(owner, revision, expires_at))

        # Acquire the writer lock before checking the deadline. The comparison
        # and update are one SQL operation, including for a first-ever insert.
        with self._connection(write=True) as db:
            now = self._now()
            if expires_at <= now:
                raise ConflictError(_CONFLICT)
            db.execute('DELETE FROM workspaces WHERE expires_at <= ?', (now,))
            if expected_revision == 0:
                cursor = db.execute("""
                    INSERT INTO workspaces(owner, revision, expires_at, sealed)
                    VALUES (?, ?, ?, ?) ON CONFLICT(owner) DO NOTHING
                """, (owner, revision, expires_at, sealed))
            else:
                cursor = db.execute("""
                    UPDATE workspaces SET revision=?, sealed=?
                    WHERE owner=? AND revision=? AND expires_at=? AND sealed IS NOT NULL
                """, (revision, sealed, owner, expected_revision, expires_at))
            if cursor.rowcount != 1:
                raise ConflictError(_CONFLICT)
        return Record(revision, expires_at, payload)

    def delete(self, token: str, *, expected_revision: int) -> None:
        owner = _owner(token)
        if not _integer(expected_revision):
            raise ConflictError(_CONFLICT)
        # Remove ciphertext now. A spent owner hash blocks stale first saves
        # until the original cutoff, when the row itself can be purged.
        with self._connection(write=True) as db:
            cursor = db.execute("""
                UPDATE workspaces SET sealed=NULL
                WHERE owner=? AND revision=? AND expires_at>? AND sealed IS NOT NULL
            """, (owner, expected_revision, self._now()))
            if cursor.rowcount != 1:
                raise ConflictError(_CONFLICT)
            db.execute('DELETE FROM job_generations WHERE owner=?', (owner,))

    def start_job(self, token: str, generation: str, payload: bytes, *, expected_revision: int,
                  predecessor=None) -> None:
        """Claim this visitor's single slot only from a current workspace."""
        if not _integer(expected_revision):
            raise ConflictError(_CONFLICT)
        self._put_job(token, generation, payload, expected_revision, predecessor=predecessor)

    def write_job(self, token: str, generation: str, payload: bytes, *, restart_proof=None) -> None:
        """A writer can advance only the generation it already owns."""
        self._put_job(token, generation, payload, None, restart_proof=restart_proof)

    def _put_job(self, token, generation, payload, expected_revision, *, predecessor=None,
                 restart_proof=None):
        owner = _owner(token)
        marker = _job_marker(owner, generation)
        if type(payload) is not bytes or len(payload) > MAX_JOB_BYTES:
            raise StoreError('任务数据无效或超过 32 MiB。')
        # Encrypt outside the write transaction, then recheck the owner, expiry,
        # and either workspace revision or current generation under the lock.
        row = self._read(owner, metadata_only=True)
        if row is None:
            raise ConflictError(_CONFLICT)
        expires_at = row[1]
        nonce = secrets.token_bytes(_NONCE_SIZE)
        sealed = nonce + _job_cipher(token).encrypt(nonce, payload, _job_aad(owner, marker, expires_at))
        grant = None
        if restart_proof is not None:
            if type(restart_proof) is not bytes or not 0 < len(restart_proof) <= MAX_RESTART_BYTES:
                raise StoreError('后台恢复信息无效。')
            # Bind to these exact encrypted bytes, not just a run ID or revision.
            nonce = secrets.token_bytes(_NONCE_SIZE)
            aad = b'StrategyLab/restart/v1\0' + hashlib.sha256(sealed).digest()
            grant = nonce + _job_cipher(token).encrypt(nonce, restart_proof, aad)
        with self._connection(write=True) as db:
            now = self._now()
            if now >= expires_at:
                db.execute('DELETE FROM workspaces WHERE owner=? AND expires_at<=?', (owner, now))
            elif expected_revision is not None:
                if predecessor is not None and not db.execute(
                        'SELECT 1 FROM jobs WHERE owner=? AND marker=?',
                        (owner, _job_marker(owner, predecessor))).fetchone():
                    raise ConflictError(_CONFLICT)
                inserted = db.execute("""
                    INSERT INTO job_generations(owner, marker)
                    SELECT owner, ? FROM workspaces
                    WHERE owner=? AND revision=? AND expires_at=? AND sealed IS NOT NULL
                    ON CONFLICT(owner, marker) DO NOTHING
                """, (marker, owner, expected_revision, expires_at))
                if inserted.rowcount != 1:
                    raise ConflictError(_CONFLICT)
                db.execute("""
                    INSERT INTO jobs(owner, marker, sealed) VALUES (?, ?, ?)
                    ON CONFLICT(owner) DO UPDATE SET marker=excluded.marker, sealed=excluded.sealed,
                        restart_proof=NULL, frozen=0
                """, (owner, marker, sealed))
                return
            else:
                updated = db.execute("""
                    UPDATE jobs SET sealed=?, restart_proof=? WHERE owner=? AND marker=? AND frozen=0
                    AND EXISTS (SELECT 1 FROM workspaces
                                WHERE owner=? AND expires_at=? AND sealed IS NOT NULL)
                """, (sealed, grant, owner, marker, owner, expires_at))
                if updated.rowcount != 1:
                    raise ConflictError(_CONFLICT)
                return
        # The expiry cleanup above needs to commit before reporting the conflict.
        raise ConflictError(_CONFLICT)

    def driver_lock(self, token, generation):
        """One live driver per server job. The kernel releases it on process exit."""
        marker = _job_marker(_owner(token), generation)
        path = self.path.parent / ('.driver-' + marker.hex())
        try:
            self._check_directory()
            with ExitStack() as stack:
                fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
                stack.callback(os.close, fd)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return None
                # A previous owner may have just unlinked its file. Never claim
                # an old inode while a successor can be locking a new one.
                opened = os.fstat(fd)
                if not opened.st_nlink or not os.path.samestat(opened, path.lstat()):
                    return None
                self._check_file(opened)
                stack.callback(path.unlink, missing_ok=True)
                return stack.pop_all()
        except OSError:
            raise StoreError('无法核对后台任务的执行状态。') from None

    def take_restart_proof(self, token, generation, payload, *, expected_revision):
        """Consume only the current server checkpoint under the original visitor."""
        owner = _owner(token)
        marker = _job_marker(owner, generation)
        with self._connection(write=True) as db:
            row = db.execute("""
                SELECT w.expires_at, j.sealed, j.restart_proof
                FROM jobs j JOIN workspaces w ON w.owner=j.owner
                WHERE j.owner=? AND j.marker=? AND w.revision=? AND w.sealed IS NOT NULL AND j.frozen=0
            """, (owner, marker, expected_revision)).fetchone()
            if not row or row[0] <= self._now():
                raise ConflictError(_CONFLICT)
            expires_at, sealed, grant = row
            if grant is None:
                return None
            if self._open_job(token, owner, marker, expires_at, sealed) != payload:
                raise ConflictError(_CONFLICT)
            db.execute('UPDATE jobs SET restart_proof=NULL WHERE owner=? AND marker=?', (owner, marker))
            if type(grant) is not bytes or not 28 < len(grant) <= MAX_RESTART_BYTES + 28:
                return None
            try:
                aad = b'StrategyLab/restart/v1\0' + hashlib.sha256(sealed).digest()
                return _job_cipher(token).decrypt(grant[:_NONCE_SIZE], grant[_NONCE_SIZE:], aad)
            except InvalidTag:
                # A damaged grant does not invalidate the authenticated work.
                return None

    def freeze_job(self, token, generation, freeze, *, expected_revision):
        """Close a remote driver to further writes without discarding its latest intent."""
        owner = _owner(token)
        marker = _job_marker(owner, generation)
        with self._connection(write=True) as db:
            row = db.execute("""
                SELECT w.expires_at, j.sealed FROM jobs j JOIN workspaces w ON w.owner=j.owner
                WHERE j.owner=? AND j.marker=? AND w.revision=? AND w.sealed IS NOT NULL
            """, (owner, marker, expected_revision)).fetchone()
            if not row or row[0] <= self._now():
                raise ConflictError(_CONFLICT)
            expires_at, sealed = row
            payload = freeze(self._open_job(token, owner, marker, expires_at, sealed))
            if type(payload) is not bytes or len(payload) > MAX_JOB_BYTES:
                raise StoreError('任务数据无效或超过 32 MiB。')
            nonce = secrets.token_bytes(_NONCE_SIZE)
            frozen = nonce + _job_cipher(token).encrypt(nonce, payload, _job_aad(owner, marker, expires_at))
            db.execute('UPDATE jobs SET frozen=1, restart_proof=NULL, sealed=? WHERE owner=? AND marker=?',
                       (frozen, owner, marker))

    def drop_job(self, token: str, generation: str) -> None:
        """Repeated or late cancellations cannot remove a successor."""
        owner = _owner(token)
        marker = _job_marker(owner, generation)
        with self._connection(write=True) as db:
            db.execute('DELETE FROM workspaces WHERE owner=? AND expires_at<=?', (owner, self._now()))
            db.execute('DELETE FROM jobs WHERE owner=? AND marker=?', (owner, marker))

    def _read_job(self, owner, marker, *, metadata_only=False):
        columns = 'w.expires_at' if metadata_only else 'w.expires_at, j.sealed'
        active = 'AND j.frozen=0' if metadata_only else ''
        with self._connection() as db:
            row = db.execute(f"""
                SELECT {columns} FROM jobs j JOIN workspaces w ON w.owner=j.owner
                WHERE j.owner=? AND j.marker=? AND w.sealed IS NOT NULL {active}
            """, (owner, marker)).fetchone()
        if row is not None:
            if not _integer(row[0]):
                raise StoreError('任务存储记录无效。')
            if row[0] <= self._now():
                self.purge_expired()
                return None
        return row

    def generation_used(self, token: str, generation: str, *, expected_revision: int) -> bool:
        """A job can disappear while its atomic start marker remains spent."""
        owner = _owner(token)
        marker = _job_marker(owner, generation)
        with self._connection() as db:
            row = db.execute("""
                SELECT EXISTS(SELECT 1 FROM job_generations WHERE owner=? AND marker=?)
                FROM workspaces WHERE owner=? AND revision=? AND expires_at>? AND sealed IS NOT NULL
            """, (owner, marker, owner, expected_revision, self._now())).fetchone()
        if row is None:
            raise ConflictError(_CONFLICT)
        return bool(row[0])

    def job_active(self, token: str, generation: str) -> bool:
        owner = _owner(token)
        return self._read_job(owner, _job_marker(owner, generation), metadata_only=True) is not None

    def load_job(self, token: str, generation: str) -> bytes | None:
        owner = _owner(token)
        marker = _job_marker(owner, generation)
        row = self._read_job(owner, marker)
        if row is None:
            return None
        expires_at, sealed = row
        payload = self._open_job(token, owner, marker, expires_at, sealed)
        if expires_at <= self._now():
            self.purge_expired()
            return None
        return payload

    @staticmethod
    def _open_job(token, owner, marker, expires_at, sealed):
        if type(sealed) is not bytes or not 28 <= len(sealed) <= MAX_JOB_BYTES + 28:
            raise StoreError('任务存储记录无效。')
        try:
            return _job_cipher(token).decrypt(sealed[:_NONCE_SIZE], sealed[_NONCE_SIZE:],
                                               _job_aad(owner, marker, expires_at))
        except InvalidTag:
            raise StoreError('任务存储记录未通过完整性检查。') from None

    def purge_expired(self) -> int:
        """Remove expired snapshots and spent owner markers, returning row count."""
        with self._connection(write=True) as db:
            return db.execute('DELETE FROM workspaces WHERE expires_at <= ?', (self._now(),)).rowcount
