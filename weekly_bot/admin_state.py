import json
from dataclasses import dataclass
from threading import Lock

from weekly_bot.settings import (
    DEFAULT_ALLOWED_USER_NAMES,
    SUPER_ADMIN_STATE_PATH,
    WEEKLY_DATA_DIR,
    WEEKLY_SUMMARY_RECEIVER_NAMES,
)


@dataclass(slots=True)
class AdminStateSnapshot:
    allowed_user_names: list[str]
    summary_receiver_names: list[str]
    schedule_state: dict[str, str]


class AdminStateStore:
    def __init__(self, path=SUPER_ADMIN_STATE_PATH) -> None:
        self.path = path
        self._lock = Lock()

    def _preferred_allowed_user_names(self, payload: dict) -> list[str]:
        if DEFAULT_ALLOWED_USER_NAMES:
            return self._normalize_names(DEFAULT_ALLOWED_USER_NAMES)
        return self._normalize_names(payload.get("allowed_user_names") or [])

    def _preferred_summary_receiver_names(self, payload: dict) -> list[str]:
        if WEEKLY_SUMMARY_RECEIVER_NAMES:
            return self._normalize_names(WEEKLY_SUMMARY_RECEIVER_NAMES)
        return self._normalize_names(payload.get("summary_receiver_names") or [])

    def _default_state(self) -> dict:
        return {
            "allowed_user_names": list(DEFAULT_ALLOWED_USER_NAMES),
            "summary_receiver_names": list(WEEKLY_SUMMARY_RECEIVER_NAMES),
            "schedule_state": {},
        }

    def _normalize_names(self, names: list[str]) -> list[str]:
        normalized: list[str] = []
        for name in names:
            value = str(name or "").replace("\u3000", " ").strip()
            if value and value not in normalized:
                normalized.append(value)
        return normalized

    def _read_unlocked(self) -> dict:
        if not self.path.exists():
            return self._default_state()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return self._default_state()

        return {
            "allowed_user_names": self._preferred_allowed_user_names(payload),
            "summary_receiver_names": self._preferred_summary_receiver_names(payload),
            "schedule_state": payload.get("schedule_state") or {},
        }

    def _write_unlocked(self, payload: dict) -> None:
        WEEKLY_DATA_DIR.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def ensure_initialized(self) -> None:
        with self._lock:
            if self.path.exists():
                return
            self._write_unlocked(self._default_state())

    def snapshot(self) -> AdminStateSnapshot:
        with self._lock:
            payload = self._read_unlocked()
        return AdminStateSnapshot(
            allowed_user_names=list(payload["allowed_user_names"]),
            summary_receiver_names=list(payload["summary_receiver_names"]),
            schedule_state=dict(payload.get("schedule_state") or {}),
        )

    def add_allowed_user(self, name: str) -> AdminStateSnapshot:
        with self._lock:
            payload = self._read_unlocked()
            payload["allowed_user_names"] = self._normalize_names(payload["allowed_user_names"] + [name])
            self._write_unlocked(payload)
            return AdminStateSnapshot(
                allowed_user_names=list(payload["allowed_user_names"]),
                summary_receiver_names=list(payload["summary_receiver_names"]),
                schedule_state=dict(payload.get("schedule_state") or {}),
            )

    def remove_allowed_user(self, name: str) -> AdminStateSnapshot:
        with self._lock:
            payload = self._read_unlocked()
            target = str(name or "").replace("\u3000", " ").strip()
            payload["allowed_user_names"] = [item for item in payload["allowed_user_names"] if item != target]
            self._write_unlocked(payload)
            return AdminStateSnapshot(
                allowed_user_names=list(payload["allowed_user_names"]),
                summary_receiver_names=list(payload["summary_receiver_names"]),
                schedule_state=dict(payload.get("schedule_state") or {}),
            )

    def add_summary_receiver(self, name: str) -> AdminStateSnapshot:
        with self._lock:
            payload = self._read_unlocked()
            payload["summary_receiver_names"] = self._normalize_names(payload["summary_receiver_names"] + [name])
            self._write_unlocked(payload)
            return AdminStateSnapshot(
                allowed_user_names=list(payload["allowed_user_names"]),
                summary_receiver_names=list(payload["summary_receiver_names"]),
                schedule_state=dict(payload.get("schedule_state") or {}),
            )

    def remove_summary_receiver(self, name: str) -> AdminStateSnapshot:
        with self._lock:
            payload = self._read_unlocked()
            target = str(name or "").replace("\u3000", " ").strip()
            payload["summary_receiver_names"] = [item for item in payload["summary_receiver_names"] if item != target]
            self._write_unlocked(payload)
            return AdminStateSnapshot(
                allowed_user_names=list(payload["allowed_user_names"]),
                summary_receiver_names=list(payload["summary_receiver_names"]),
                schedule_state=dict(payload.get("schedule_state") or {}),
            )

    def get_schedule_marker(self, key: str) -> str:
        with self._lock:
            payload = self._read_unlocked()
            return str((payload.get("schedule_state") or {}).get(key) or "")

    def set_schedule_marker(self, key: str, value: str) -> None:
        with self._lock:
            payload = self._read_unlocked()
            schedule_state = dict(payload.get("schedule_state") or {})
            schedule_state[key] = value
            payload["schedule_state"] = schedule_state
            self._write_unlocked(payload)
