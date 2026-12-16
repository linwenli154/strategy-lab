"""One owner's atomic, time-limited workspace. No Streamlit dependency here."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
import time

from analyst_view import validated as valid_views
from project_snapshot import dump_project, load_project
from visitor_store import ConflictError, StoreError, VisitorStore, MAX_WORKSPACE_BYTES

GUEST_SECONDS = 24 * 60 * 60
MODES = {'ai': 'AI 研究', 'local': '本地研究'}
VIEWS = ('研究报告', '专家会议', '资料库', '讨论记录')


def _grants(state):
    return [k for k, p in state['workspace_projects'].items() if p.get('material_consent') is True]


def _metadata(state):
    ids = state['workspace_projects']
    return {
        'format': 1,
        'analyst': valid_views({k:v for k,v in state.get('analyst_entries',{}).items() if k in ids},ids),
        'mode': state['workspace_mode'],
        'active': state['workspace_active'],
        'grants': _grants(state),
        'views': {k: v for k, v in state['project_views'].items() if k in ids},
        'notes': {k: v for k, v in state['project_notes'].items() if k in ids},
    }


def encode_workspace(state):
    # JSON lines allow large tabular uploads without double-encoding every string.
    # Deliberately omit widget state, user identity, unfinished uploads and drafts.
    meta = _metadata(state)
    lines = [json.dumps(meta, ensure_ascii=False, separators=(',', ':')).encode()]
    size = len(lines[0])
    for key, project in state['workspace_projects'].items():
        if project['id'] != key:
            raise ValueError('项目编号不一致')
        # The header is the sole authority for grants. A withdrawal always
        # shrinks it, even if the rest of the library is at the byte limit.
        data = dump_project(dict(project, material_consent=False))
        size += len(data) + 1
        if size > MAX_WORKSPACE_BYTES or b'\n' in data:
            raise ValueError('工作区无法保存')
        lines.append(data)
    return b'\n'.join(lines)


def decode_workspace(raw):
    """Validate all references before changing any visible state."""
    try:
        if len(raw) > MAX_WORKSPACE_BYTES:
            raise ValueError
        head, *lines = raw.split(b'\n')
        meta = json.loads(head)
        if not isinstance(meta, dict) or meta.get('format') != 1 or meta['mode'] not in MODES.values():
            raise ValueError
        projects = {}
        for line in lines:
            p = load_project(line)
            if p['id'] in projects:
                raise ValueError
            projects[p['id']] = p
        active, views, notes = meta['active'], meta['views'], meta['notes']
        if not all(isinstance(d, dict) for d in (active, views, notes)) or active.keys() != MODES.keys():
            raise ValueError
        for kind, pid in active.items():
            if pid is not None and projects[pid]['workspace_kind'] != kind:
                raise ValueError
        grants = meta['grants']
        if (not isinstance(grants, list) or not set(grants) <= projects.keys()
                or any(p['material_consent'] for p in projects.values())):
            raise ValueError
        for pid in grants:
            projects[pid]['material_consent'] = True
        for pid, view in views.items():
            if pid not in projects or view not in VIEWS:
                raise ValueError
        for pid, entries in notes.items():
            if pid not in projects or not isinstance(entries, list) or not all(isinstance(x, str) for x in entries):
                raise ValueError
        return dict(workspace_projects=projects, workspace_active=active,
                    analyst_entries=valid_views(meta.get('analyst',{}),projects),
                    workspace_mode=meta['mode'], project_views=views, project_notes=notes)
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError('工作区记录损坏或版本不受支持') from None


@dataclass
class GuestLibrary:
    store: VisitorStore = field(repr=False)
    token: str = field(repr=False)
    revision: int = 0
    expires_at: int = 0
    _digest: bytes = field(default=b'', repr=False)

    def __post_init__(self):
        if not isinstance(self.token, str) or not re.fullmatch('[0-9a-f]{64}', self.token):
            raise ValueError('访客凭证无效')

    @property
    def visitor(self):
        # The task queue and quota counters never need the recovery credential.
        return hashlib.sha256(b'strategy-lab:worker:v1:' + self.token.encode()).hexdigest()[:32]

    def restore(self):
        row = self.store.load(self.token)
        if not row:
            return None
        restored = decode_workspace(row.payload)
        self.revision = row.revision
        self.expires_at = row.expires_at
        self._digest = hashlib.sha256(row.payload).digest()
        return restored

    def _save(self, data, deadline):
        digest = hashlib.sha256(data).digest()
        if self._digest == digest:
            return
        saved = self.store.save(self.token, data, expected_revision=self.revision, expires_at=deadline)
        self.revision, self.expires_at = saved.revision, saved.expires_at
        self._digest = digest

    def _withdraw_from_saved_copy(self, state):
        # New content may be too large to save. Keep the last good data,
        # remove revoked grants and never add a grant in this failure path.
        row = self.store.load(self.token)
        if row is None or row.revision != self.revision:
            raise ConflictError('项目已变更')
        head, projects = row.payload.split(b'\n', 1)
        meta = json.loads(head)
        allowed = set(_grants(state))
        meta['grants'] = [pid for pid in meta['grants'] if pid in allowed]
        # On failed checkpoints, withdrawals must survive even if the new copy is too large.
        for pid, views in meta.get('analyst',{}).items():
            live = state.get('analyst_entries',{}).get(pid,{})
            meta['analyst'][pid] = {k:v for k,v in views.items() if live.get(k)==v}
        updated = json.dumps(meta, ensure_ascii=False, separators=(',', ':')).encode()
        # A failed oversized edit must not revive an earlier file grant or
        # recover a deleted attachment through the last valid project copy.
        lines = []
        for line in projects.split(b'\n'):
            if b'"council"' in line:
                saved = json.loads(line)['project']
                live = state['workspace_projects'].get(saved['id'], {})
                old = saved.get('council') or {}
                if old and (old.get('files', []) != live.get('council', {}).get('files', [])
                            or saved['id'] not in allowed and saved['id'] in json.loads(head)['grants']):
                    del saved['council']
                    line = json.dumps(dict(version=1,project=saved),ensure_ascii=False,
                                      separators=(',', ':')).encode()
            lines.append(line)
        data = b'\n'.join([updated, *lines])
        if data != row.payload:
            self._save(data, row.expires_at)

    def checkpoint(self, state, *, now=None):
        if not self.revision and not state['workspace_projects']:
            return
        now = int(time.time() if now is None else now)
        deadline = self.expires_at or now + GUEST_SECONDS
        if deadline <= now:
            raise ConflictError('访客项目已过期')
        try:
            self._save(encode_workspace(state), deadline)
        except ConflictError:
            raise
        except (ValueError, StoreError):
            if self.revision:
                self._withdraw_from_saved_copy(state)
            raise

    def delete(self):
        if self.revision:
            self.store.delete(self.token, expected_revision=self.revision)
