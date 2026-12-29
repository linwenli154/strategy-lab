"""Recover delivered cloud reports from the original tab after ephemeral storage loss.

The visitor credential alone cannot mint archives. No model client, job, file
grant, or deployment secret is recoverable from the tab. The server's live
workspace and deletion markers always take precedence.
"""
import base64
import hmac
import os
import re
import struct
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from project_library import GUEST_SECONDS, decode_workspace, encode_workspace
from visitor_store import ConflictError

_DOMAIN = b"strategy-lab/tab/reports/v1\x00"
_RAW = 8 * 1024 * 1024
_MAX = 1_750_000


def _cipher(config, token):
    if (config.allow_public is not True or not config._key or
            not re.fullmatch("[a-f0-9]{64}", token)):
        raise ValueError
    return AESGCM(hmac.digest(config._key.encode(), _DOMAIN + bytes.fromhex(token), "sha256"))


def _delivered(run):
    from joint_publication import check, review_view

    if (not run or run.get("status") not in ("completed", "partial", "complete")
            or not run.get("report") or not run.get("report_supported")
            or run.get("async_request_outcome_unknown") or run.get("step_open")
            or run.get("data_stale") or (run.get("joint") or {}).get("route") != "cloud"):
        return False
    if run.get("joint", {}).get("opinion_protocol") == 1:
        # Restore the verified document even when an opinion needs more evidence.
        # No interrupted calls, incomplete bills or upload permissions are resumed.
        return bool(check(run) and all(
            not c.get("unconfirmed") and c.get("code") in ("ok", "incomplete")
            and c.get("usage", {}).get("cost") is not None for c in run["joint"]["calls"]))
    shown = review_view(run)
    return (shown.get("status") in ("completed", "complete")
            and (check(shown) or {}).get("valid_count") == 6)


def _historical(run):
    """Retain the verified parent of an amendment even with a disputed ballot.

    Never promote an invalid ballot, carry a running job or reactivate a
    pending charge. The old review remains marked incomplete in the history.
    """
    from joint_publication import check
    j = (run or {}).get("joint") or {}
    return bool(j.get("route") == "cloud" and run.get("status") == "partial"
                and run.get("report_supported") and not run.get("data_stale")
                and not run.get("async_request_outcome_unknown") and not run.get("step_open")
                and not j.get("private") and not j.get("signed") and check(run)
                and all(not c.get("unconfirmed") and c.get("code") in ("ok", "incomplete")
                        and c.get("usage", {}).get("cost") is not None for c in j["calls"])
                and all(c.get("code") == "ok" for c in j["calls"][-6:]))


def _report(run):
    # Keep the immutable research, including cited excerpts, but not
    # worker identity, unfinished work, runtime configuration or grants.
    omitted = {"config", "resume_policy", "job_generation", "pending_action",
               "request_progress", "step_open", "background_dispatch_token",
               "prior_report", "private_context", "conversation", "authorized",
               "material_consent", "hosted_consent", "consent", "service_binding"}
    return {k: v for k, v in run.items() if k not in omitted}


def _reports(state):
    from research_workspace import new_workspace_project

    selected = state["workspace_active"]["ai"]
    projects = {}
    for pid, p in state["workspace_projects"].items():
        run = p.get("run")
        if (p.get("workspace_kind") != "ai" or p.get("research_case")
                or p.get("study_example") or p.get("mode") != "live" or not _delivered(run)):
            continue
        item = new_workspace_project("ai", run["question"])
        item.update(id=pid, company=p["company"], identity=p["identity"], created=p["created"],
                    data_version=p["data_version"], run=_report(run),
                    run_history=[_report(old) for old in p.get("run_history", []) if _delivered(old) or (
                        (run["joint"].get("refresh") or {}).get("parent_seal")
                        and run["joint"]["refresh"]["parent_seal"] == (old.get("joint") or {}).get("seal")
                        and _historical(old))])
        projects[pid] = item
    if not projects:
        return None
    active = selected if selected in projects else next(reversed(projects))
    return dict(workspace_projects=projects, workspace_active={"ai": active, "local": None},
                workspace_mode="AI 研究", project_views={}, project_notes={})


def capture(config, library):
    """Only archive a committed revision. An empty result means keep the last good copy."""
    if not library.revision:
        return ""
    now = int(library.store.clock())
    row = library.store.load(library.token)
    if (not row or row.revision != library.revision or row.expires_at != library.expires_at
            or not now < row.expires_at <= now + GUEST_SECONDS):
        return ""
    state = _reports(decode_workspace(row.payload))
    if not state:
        return ""
    raw = encode_workspace(state)
    if (len(raw) > _RAW or library.token.encode() in raw or config._key.encode() in raw
            or library.store.revision(library.token) != row.revision):
        return ""
    header = struct.pack(">QQ", now, row.expires_at)
    nonce = os.urandom(12)
    sealed = _cipher(config, library.token).encrypt(nonce, zlib.compress(raw, 3), _DOMAIN + header)
    blob = base64.urlsafe_b64encode(header + nonce + sealed)
    return "" if len(blob) > _MAX else blob.decode("ascii")


def restore(config, library, text):
    """Authenticate and insert only on a missing workspace, preserving absolute expiry."""
    if (library.revision or type(text) is not str or not 64 <= len(text) <= _MAX):
        return None
    try:
        blob = base64.b64decode(text, altchars=b"-_", validate=True)
        if base64.urlsafe_b64encode(blob).decode("ascii") != text:
            return None
        issued, deadline = struct.unpack(">QQ", blob[:16])
        if not issued <= int(library.store.clock()) < deadline <= issued + GUEST_SECONDS:
            return None
        body = _cipher(config, library.token).decrypt(blob[16:28], blob[28:], _DOMAIN + blob[:16])
        stream = zlib.decompressobj()
        raw = stream.decompress(body, _RAW + 1)
        if len(raw) > _RAW or not stream.eof or stream.unused_data:
            return None
        state = _reports(decode_workspace(raw))
        if state is None:
            return None
        data = encode_workspace(state)
        # expected_revision=0 is an INSERT ... ON CONFLICT DO NOTHING.
        # This also blocks an existing, intentionally deleted guest (sealed=NULL).
        library.store.save(library.token, data, expires_at=deadline, expected_revision=0)
    except ConflictError:
        return library.restore()
    except Exception:
        return None
    return library.restore()


def offer(config, token, text):
    if type(text) is str and 0 < len(text) <= 4096:
        try:
            import joint_checkpoint
            joint_checkpoint.offer(config, token, text)
        except Exception:
            pass


def outgoing(config, library, state):
    """Independent recovery channels. Never expose a credential in component data."""
    try:
        import joint_checkpoint
        usage = joint_checkpoint.capture(config, library.token)
        if type(usage) is not str or len(usage) > 4096:
            usage = ""
    except Exception:
        usage = ""
    suffix = library.token[-16:]
    stamp = (suffix, library.revision, library.expires_at, 2)
    try:
        if stamp != state.get("_reports_stamp"):
            state["_reports_capsule"] = capture(config, library)
            state["_reports_stamp"] = stamp
        report = state["_reports_capsule"]
    except Exception:
        report = ""
    return dict(writing=True, tag=suffix, expires=library.expires_at, reports=report, usage=usage)


def bridge(source):
    """Extend the existing tab identity checks. The write path cannot trigger a rerun."""
    visitor = source.replace("export default function", "function openVisitor", 1)
    return visitor + r"""
export default function ({data, setStateValue}) {
  const name = "strategy-lab.guest.v1." + location.pathname;
  const reports = name + ".reports.v1", usage = name + ".usage.v1";
  const clear = () => {
    sessionStorage.removeItem(reports);
    sessionStorage.removeItem(usage);
  };
  // Invalidate other open tabs when an opted-in visitor clears the project.
  // The channel never carries the visit credential, the capsule or the report.
  const slot = Symbol.for(name + ".archiveChannel");
  if (data.revoke && typeof window.BroadcastChannel === "function") {
    try {
      const out = new window.BroadcastChannel(name + ".clear." + data.revoke);
      out.postMessage("clear");
      out.close();
    } catch { /* Server deletion and token rotation remain authoritative. */ }
  }
  if (data.writing) {
    try {
      const token = sessionStorage.getItem(name);
      if (!token || token.slice(-16) !== data.tag) return;
      if (typeof window.BroadcastChannel === "function") {
        try {
          window[slot]?.close();
          const channel = new window.BroadcastChannel(name + ".clear." + data.tag);
          window[slot] = channel;
          channel.onmessage = event => {
            if (event.data === "clear" && sessionStorage.getItem(name) === token) {
              sessionStorage.removeItem(name);
              clear();
              channel.close();
            }
          };
        } catch { /* Optional, same-origin revocation notification. */ }
      }
      const put = (key, value, expires) => {
        if (!value || (expires && expires * 1000 <= Date.now())) return;
        try { sessionStorage.setItem(key, JSON.stringify({tag:data.tag, value, expires})); }
        catch { /* Quota errors leave the previous value intact. */ }
      };
      put(usage, data.usage, data.expires);
      put(reports, data.reports, data.expires);
    } catch { /* A blocked tab remains usable without recovery. */ }
    return;
  }
  openVisitor({data, setStateValue(field, reply) {
    // A separate random quota identifier conveys no rights to a workspace.
    // Never copy the tab token, report, or billing capsule into localStorage.
    if (/^[a-f0-9]{32}$/.test(data.quotaSeed || "")) {
      try {
        const quota = name + ".public.daily";
        if (!/^[a-f0-9]{32}$/.test(localStorage.getItem(quota) || "")) {
          localStorage.setItem(quota, data.quotaSeed);
        }
        reply.browserQuota = localStorage.getItem(quota);
      } catch { /* Private storage can still use a per-workspace quota. */ }
    }
    if (reply.token && !reply.blocked) {
      try {
        if (data.rotate || reply.token === data.seed) clear();
        else {
          const get = (key, max) => {
            try {
              const raw = sessionStorage.getItem(key);
              if (!raw || raw.length > max + 150) return "";
              const old = JSON.parse(raw);
              if (old.tag === reply.token.slice(-16) &&
                  (!old.expires || old.expires * 1000 > Date.now()) &&
                  typeof old.value === "string" && old.value.length <= max) return old.value;
              sessionStorage.removeItem(key);
            } catch { /* A corrupt report cannot block the independent cost check. */ }
            return "";
          };
          reply.usage = get(usage,4096);
          reply.reports = get(reports,1750000);
        }
      } catch { /* Always complete the original visitor handshake. */ }
    }
    setStateValue(field, reply);
  }});
}
"""
