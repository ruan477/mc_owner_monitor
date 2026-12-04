"""Portable defaults and normalization shared by settings API and runtime."""
from copy import deepcopy
from .permissions import permission_defaults

DEFAULTS = {
    **permission_defaults({}), "owner_ids": [], "enabled": True, "log_tail_enabled": False, "log_path": "logs/latest.log",
    "direct_push": True, "direct_push_sessions": [],
    "inject_scope": "all", "inject_whitelist": [], "alert_sessions": [],
    "alert_event_types": ["tick_lag", "crash", "error"],
    "alert_repeat_hits": 2, "alert_repeat_window_seconds": 60,
    "alert_report_prompt": '收到本告警后必须立即向先生报告，不允许自行沉默或延后。请简要说明事件类型、发生时间、落后毫秒/ticks、在线玩家数；未知数据明确标注未知。报告必须通过正常回复通道发出，同时镜像到游戏内。',
    "alert_turn_timeout_seconds": 120,
    "reply_sessions": [], "tick_threshold_ms": 3000, "snapshot_count": 12,
    "snapshot_chars": 2000, "alert_cooldown_minutes": 5,
    "rcon_enabled": False, "rcon_host": "127.0.0.1", "rcon_port": 25575,
    "rcon_password": "", "rcon_timeout": 5, "wake_keywords": ["@纺希", "纺希", "bot"],
    "proactive_rate": 0, "reply_target": "player", "chat_history_count": 8,
    "player_identities": [], "default_identity": "", "mirror_to_game": True,
    "log_encoding": "auto", "reply_prefix": "纺希", "log_watch_timeout_ms": 30000, "pusher_enabled": True, "pusher_host": "127.0.0.1",
    "pusher_port": 25599, "heartbeat_timeout_seconds": 15,
}
BOUNDS = {"pusher_port": (1024, 65535), "log_watch_timeout_ms": (1000, 600000),
          "heartbeat_timeout_seconds": (5, 600), "alert_repeat_hits": (1, 20), "alert_repeat_window_seconds": (1, 600),
          "alert_turn_timeout_seconds": (10, 600), "tick_threshold_ms": (1000, 3600000), "snapshot_count": (1, 12),
          "snapshot_chars": (256, 2000), "alert_cooldown_minutes": (1, 1440),
          "rcon_port": (1, 65535), "rcon_timeout": (1, 30), "proactive_rate": (0, 100), "chat_history_count": (0, 50)}
SESSION_FIELDS = ("inject_whitelist", "act_whitelist", "alert_sessions", "reply_sessions", "direct_push_sessions")


def normalize_config(raw):
    cfg = deepcopy(DEFAULTS)
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if k in DEFAULTS})
    for key, (low, high) in BOUNDS.items():
        try:
            if isinstance(cfg[key], bool):
                raise ValueError()
            cfg[key] = max(low, min(high, int(cfg[key])))
        except (ValueError, TypeError, OverflowError):
            cfg[key] = DEFAULTS[key]
    for key in ("enabled", "rcon_enabled", "mirror_to_game", "direct_push", "pusher_enabled", "log_tail_enabled"):
        if not isinstance(cfg[key], bool):
            cfg[key] = DEFAULTS[key]
    if cfg.get("reply_target") not in ("player", "all"):
        cfg["reply_target"] = DEFAULTS["reply_target"]
    if not isinstance(cfg.get("default_identity"), str):
        cfg["default_identity"] = DEFAULTS["default_identity"]
    rows = cfg.get("player_identities")
    cfg["player_identities"] = (list(dict.fromkeys(str(r).strip() for r in rows if isinstance(r, str) and "=" in r))
                                if isinstance(rows, list) else [])
    if not isinstance(cfg.get("alert_report_prompt"), str) or not cfg["alert_report_prompt"].strip():
        cfg["alert_report_prompt"] = DEFAULTS["alert_report_prompt"]
    for key in ("log_path", "rcon_host", "rcon_password", "log_encoding", "reply_prefix", "pusher_host"):
        if not isinstance(cfg[key], str):
            cfg[key] = DEFAULTS[key]
    for key in SESSION_FIELDS + ("wake_keywords",):
        values = cfg[key]
        cfg[key] = list(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip())) if isinstance(values, list) else []
        if key in SESSION_FIELDS:
            cfg[key] = [sid for sid in cfg[key] if len(sid.split(":", 2)) == 3 and sid.split(":", 2)[1] in ("dm", "gm") and all(sid.split(":", 2))]
    cfg["log_encoding"] = {"utf8": "utf-8"}.get(str(cfg.get("log_encoding") or "").strip().lower(),
                                                str(cfg.get("log_encoding") or "").strip().lower())
    if cfg["log_encoding"] not in ("", "auto", "utf-8", "cp936", "gb18030", "cp932"):
        cfg["log_encoding"] = "auto"
    if cfg["inject_scope"] not in ("all", "whitelist"):
        cfg["inject_scope"] = "all"
    kinds = cfg.get("alert_event_types")
    supported = {"tick_lag", "crash", "error", "warning", "join", "leave", "backup_start", "backup_done", "recovered"}
    cfg["alert_event_types"] = list(dict.fromkeys(k for k in kinds if isinstance(k, str) and k in supported)) if isinstance(kinds, list) else deepcopy(DEFAULTS["alert_event_types"])
    cfg.update(permission_defaults(raw))
    # Validate the whitelist after permission_defaults has normalized it.
    cfg["act_whitelist"] = [s for s in cfg["act_whitelist"] if len(s.split(":", 2)) == 3 and s.split(":", 2)[1] in ("dm", "gm") and all(s.split(":", 2))]
    return cfg


def public_config(cfg):
    result = deepcopy(cfg)
    result["rcon_password"] = ""
    result["rcon_password_set"] = bool(cfg.get("rcon_password"))
    return result
