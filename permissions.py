"""Fail-closed identity checks; game names and group roles never grant operations."""
import json
from datetime import datetime, timezone
from pathlib import Path


REFUSAL = "抱歉，服务器操作仅限已授权的所有者执行。"


def permission_defaults(raw):
    raw = raw if isinstance(raw, dict) else {}
    result = {"owner_mode": raw.get("owner_mode") if raw.get("owner_mode") in ("framework", "custom") else "framework",
              "act_scope": "whitelist"}
    for key in ("act_whitelist", "owner_ids", "owner_names"):
        value = raw.get(key, [])
        result[key] = list(dict.fromkeys(s.strip() for s in value if isinstance(s, str) and s.strip())) if isinstance(value, list) else []
    return result


def event_sid(event):
    return getattr(event, "sid", None) or getattr(getattr(event, "session", None), "sid", "")


def event_sender(event):
    direct = getattr(event, "sender", None) or getattr(getattr(event, "message", None), "sender", None)
    if direct is not None:
        return direct
    messages = getattr(event, "messages", []) or []
    ids = {str(getattr(getattr(m, "sender", None), "user_id", "")) for m in messages}
    if len(ids) == 1 and "" not in ids:
        return messages[0].sender
    return None  # Mixed batches must never borrow one participant's authority.


class Permissions:
    def __init__(self, config=None, audit_path=None, log=None, ctx=None, framework_path=None):
        self.config = config if isinstance(config, dict) else {}
        self.audit_path = Path(audit_path) if audit_path is not None else None
        self.log, self.ctx = log, ctx
        self.framework_path = framework_path

    @staticmethod
    def _trusted_sid(user_id, event):
        """Require a trusted transport event and its actual sender, even in custom mode."""
        sid = event_sid(event)
        parts = sid.split(":", 2) if isinstance(sid, str) else []
        sender = event_sender(event)
        if (len(parts) != 3 or not all(parts) or parts[1] not in ("dm", "gm")
                or not isinstance(user_id, str) or not user_id
                or str(getattr(sender, "user_id", "")) != user_id):
            return None
        if parts[1] == "dm" and parts[2] != user_id:
            return None
        return parts

    def _framework_allowed(self, sid):
        try:
            agent = self.ctx.get_plugin_inst("agent") if self.ctx else None
            if agent is not None:
                checks = [getattr(agent, name, None) for name in
                          ("_is_file_session_allowed", "_is_exec_session_allowed")]
                if all(callable(check) for check in checks):
                    return any(check(sid) is True for check in checks)
        except Exception:
            return False  # A failed live check must never be overridden by disk config.
        try:
            if self.framework_path is None:
                if self.ctx is None:
                    return False
                from core.utils.path_utils import get_config_path
                path = get_config_path() / "plugins" / "agent.json"
            else:
                path = Path(self.framework_path)
            # WebChat's adapter override cannot be reconstructed from agent.json.
            if sid.startswith("webchat:"):
                return False
            cfg = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(cfg, dict):
                return False
            for name in ("file_access", "exec_access"):
                section = cfg.get(name, {})
                if not isinstance(section, dict):
                    continue
                entries = section.get("session_list", [])
                mode = section.get("permission_mode", "allow_list")
                if not isinstance(entries, list) or mode not in ("allow_list", "deny_list"):
                    continue
                listed = sid in [str(v) for v in entries if isinstance(v, (str, int)) and not isinstance(v, bool)]
                if (listed if mode == "allow_list" else not listed):
                    return True
        except (OSError, ValueError, TypeError, ImportError):
            pass
        return False

    def _mc_owner_message(self, message, user_id):
        """Require an explicit owner-name mapping; fallback identities grant nothing."""
        from .mc_session import identity_map
        extra = getattr(message, "extra", None) or {}
        player = extra.get("mc_player")
        names = {name.casefold() for name in permission_defaults(self.config)["owner_names"]}
        return (isinstance(player, str) and player.casefold() in names
                and not extra.get("mc_monitor_id")
                and identity_map(self.config).get(player.casefold()) == user_id
                and str(getattr(getattr(message, "sender", None), "user_id", "")) == user_id)

    def is_owner(self, user_id, event=None):
        parts = self._trusted_sid(user_id, event)
        if parts is None:
            return False
        cfg = permission_defaults(self.config)
        if parts[0] == "mc":
            from .mc_session import SID
            # Never borrow another MC session or a participant in a mixed batch.
            messages = getattr(event, "messages", None) or []
            if any(str(getattr(getattr(m, "sender", None), "user_id", "")) != user_id
                   for m in messages):
                return False
            if not messages:
                message = getattr(event, "message", None)
                messages = [message] if message is not None else []
            return (event_sid(event) == SID and bool(cfg["owner_ids"])
                    and user_id in cfg["owner_ids"] and bool(messages)
                    and all(self._mc_owner_message(m, user_id) for m in messages))
        if cfg["owner_mode"] == "custom":
            return user_id in cfg["owner_ids"]
        # Check both the current session and the sender's personal SID. A group
        # grant alone can never authorize any member as a server operator.
        personal = f"{parts[0]}:dm:{user_id}"
        return self._framework_allowed(":".join(parts)) and self._framework_allowed(personal)

    def can_act(self, sid):
        return bool(sid) and sid in permission_defaults(self.config)["act_whitelist"]

    def can_operate(self, user_id, sid, event=None):
        return event_sid(event) == sid and self.can_act(sid) and self.is_owner(user_id, event)

    def mc_allowed_tools(self, event):
        """Single policy for both MC tool advertisement and execution interception."""
        allowed = {"mc_status", "mc_recent_events", "session_send"}
        from .mc_session import SID
        user_id = str(getattr(event_sender(event), "user_id", ""))
        if event_sid(event) == SID and self.can_operate(user_id, SID, event):
            allowed.add("mc_rcon_exec")
        return allowed

    def require(self, user_id, sid, action, event=None):
        allowed = self.can_operate(user_id, sid, event)
        self.audit(user_id, sid, action, allowed)
        if not allowed:
            raise PermissionError(REFUSAL)

    def audit(self, user_id, sid, action, allowed):
        record = {"time": datetime.now(timezone.utc).isoformat(), "user_id": str(user_id)[:100],
                  "sid": str(sid)[:200], "action": str(action)[:100], "allowed": bool(allowed)}
        if self.log:
            self.log.info("[mc_owner_monitor][audit] %s", json.dumps(record, ensure_ascii=False))
        if self.audit_path is not None:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
