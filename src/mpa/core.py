from __future__ import annotations

import hashlib
import json
import random
import time
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable

from web3 import Web3

DEFAULT_T_WAIT = 3600    # 1 saat
DEFAULT_T_EXPIRE = 14400 # 4 saat
DEFAULT_T_EXEC = 3600    # 1 saat


class RequestStatus(StrEnum):
    PENDING = "Pending"
    APPROVED = "Approved"
    DENIED = "Denied"
    EXPIRED = "Expired"
    STALE = "Stale"
    EXECUTED = "Executed"


class VoteType(StrEnum):
    APPROVE = "Approve"
    REJECT = "Reject"


@dataclass
class PolicyConfig:
    version: int
    primaries: tuple[str, str, str]
    backup: str
    t_wait: int
    t_expire: int
    t_exec: int


@dataclass
class PolicyProposal:
    proposal_id: int
    proposer: str
    base_policy_version: int
    new_primaries: tuple[str, str, str]
    new_backup: str
    new_t_wait: int
    new_t_expire: int
    new_t_exec: int
    approvals: int
    applied: bool
    stale: bool
    created_at: int


@dataclass
class RequestRecord:
    request_id: int
    action_hash: bytes
    requester: str
    policy_version: int
    status: RequestStatus
    is_emergency: bool
    created_at: int
    approved_at: int | None
    executed_at: int | None
    primary_approvals: int
    primary_rejections: int
    backup_approved: bool
    outcome_hash: bytes | None
    t_wait: int
    t_expire: int
    t_exec: int


@dataclass
class TxResult:
    success: bool
    gas_used: int = 0
    storage_delta_bytes: int = 0
    timestamp: int = 0
    wall_time_ms: float = 0.0
    error: str | None = None


@dataclass
class AuditEvent:
    index: int
    event_type: str
    timestamp: int
    actor: str
    entity_id: int
    payload: dict[str, Any] = field(default_factory=dict)
    gas_used: int = 0
    prev_hash: str | None = None
    event_hash: str | None = None


@dataclass
class ActionEnvelope:
    backup_id: str
    nonce: str
    action: str = "DELETE_TEST_BACKUP"
    env: str = "lab"

    def action_hash(self) -> bytes:
        return compute_action_hash(self.backup_id, self.nonce, self.action, self.env)


@dataclass
class ExecutionResult:
    executed: bool
    reason: str
    outcome_hash: bytes | None = None
    receipt: TxResult | None = None


def _canonical_json(data: dict[str, Any]) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def compute_action_hash(
    backup_id: str,
    nonce: str,
    action: str = "DELETE_TEST_BACKUP",
    env: str = "lab",
) -> bytes:
    payload = {
        "action": action,
        "backup_id": backup_id,
        "env": env,
        "nonce": nonce,
    }
    return bytes(Web3.keccak(_canonical_json(payload)))


def compute_outcome_hash(
    action_hash: bytes,
    deleted_content_sha256: str,
    status: str = "DELETED",
) -> bytes:
    if len(action_hash) != 32:
        raise ValueError(f"action_hash 32 byte olmali, gelen: {len(action_hash)}")
    payload = {
        "action_hash": "0x" + action_hash.hex(),
        "deleted_content_sha256": deleted_content_sha256,
        "status": status,
    }
    return bytes(Web3.keccak(_canonical_json(payload)))


class SimClock:
    """Ileri yonlu deterministik simule saat."""

    def __init__(self, start_time: int | None = None) -> None:
        self._now = int(time.time()) if start_time is None else int(start_time)
        self._hooks: list[Callable[[int], None]] = []

    def now(self) -> int:
        return self._now

    def advance(self, seconds: int) -> int:
        if seconds < 0:
            raise ValueError(f"Saat geriye alinamaz: {seconds}")
        if seconds == 0:
            return self._now
        return self.set_time(self._now + int(seconds))

    def set_time(self, timestamp: int) -> int:
        ts = int(timestamp)
        if ts < self._now:
            raise ValueError(f"Saat geriye alinamaz: {ts} < {self._now}")
        if ts == self._now:
            return self._now
        self._now = ts
        for hook in self._hooks:
            hook(self._now)
        return self._now

    def register_hook(self, hook: Callable[[int], None]) -> None:
        self._hooks.append(hook)


@dataclass
class BackupItem:
    backup_id: str
    content_sha256: str
    size_bytes: int
    exists: bool = True
    deleted_at: int | None = None
    deleted_out_of_band: bool = False


class SyntheticBackupStore:
    """Sabit seed ile uretilen izole sentetik test yedegi deposu."""

    def __init__(
        self,
        seed: int = 42,
        count: int = 5,
        base_dir: Path | None = None,
        payload_size: int = 256,
    ) -> None:
        if count < 1 or payload_size < 1:
            raise ValueError("count ve payload_size >= 1 olmali")
        self.seed = int(seed)
        self.base_dir = Path(base_dir) if base_dir is not None else None
        if self.base_dir is not None:
            self.base_dir.mkdir(parents=True, exist_ok=True)

        rng = random.Random(self.seed)
        self._items: dict[str, BackupItem] = {}

        for i in range(count):
            bid = f"backup-{i:03d}"
            payload = rng.randbytes(payload_size)
            digest = hashlib.sha256(payload).hexdigest()
            self._items[bid] = BackupItem(bid, digest, len(payload))
            if self.base_dir is not None:
                (self.base_dir / f"{bid}.bak").write_bytes(payload)

    def list_backups(self) -> list[BackupItem]:
        return [self._items[k] for k in sorted(self._items)]

    def get_backup(self, backup_id: str) -> BackupItem:
        if backup_id not in self._items:
            raise KeyError(f"Bilinmeyen yedek: {backup_id}")
        return self._items[backup_id]

    def exists(self, backup_id: str) -> bool:
        return self.get_backup(backup_id).exists

    def delete_backup(self, backup_id: str, deleted_at: int | None = None) -> str:
        item = self.get_backup(backup_id)
        if not item.exists:
            raise RuntimeError(f"Yedek zaten silinmis: {backup_id}")
        item.exists = False
        item.deleted_at = deleted_at
        if self.base_dir is not None:
            p = self.base_dir / f"{backup_id}.bak"
            if p.exists():
                p.unlink()
        return item.content_sha256

    def out_of_band_delete(self, backup_id: str, deleted_at: int | None = None) -> str:
        digest = self.delete_backup(backup_id, deleted_at=deleted_at)
        self._items[backup_id].deleted_out_of_band = True
        return digest

    def deleted_backup_ids(self) -> set[str]:
        return {k for k, v in self._items.items() if not v.exists}

    def active_backup_ids(self) -> set[str]:
        return {k for k, v in self._items.items() if v.exists}
