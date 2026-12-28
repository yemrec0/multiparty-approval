from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from web3 import Web3


DEFAULT_T_EXPIRE = 14400  # 4 saat
DEFAULT_T_EXEC = 3600     # 1 saat


class RequestStatus(StrEnum):
    PENDING = "Pending"
    APPROVED = "Approved"
    DENIED = "Denied"
    EXPIRED = "Expired"
    EXECUTED = "Executed"


class VoteType(StrEnum):
    APPROVE = "Approve"
    REJECT = "Reject"


@dataclass(frozen=True)
class PolicyConfig:
    version: int
    primaries: tuple[str, str, str]
    t_expire: int
    t_exec: int


@dataclass(frozen=True)
class RequestRecord:
    request_id: int
    action_hash: bytes
    requester: str
    policy_version: int
    status: RequestStatus
    created_at: int
    approved_at: int | None
    executed_at: int | None
    primary_approvals: int
    primary_rejections: int
    outcome_hash: bytes | None


@dataclass(frozen=True)
class TxReceiptInfo:
    success: bool
    gas_used: int
    storage_delta_bytes: int
    timestamp: int
    wall_time_ms: float
    error: str | None = None


@dataclass(frozen=True)
class AuditEvent:
    index: int
    event_type: str
    timestamp: int
    actor: str
    entity_id: int
    payload: dict[str, Any]
    gas_used: int = 0


def _canonical_json_bytes(data: dict[str, Any]) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def compute_action_hash(
    backup_id: str,
    nonce: str,
    action: str = "DELETE_TEST_BACKUP",
    env: str = "lab",
) -> bytes:
    """Deterministik actionHash (32 bayt keccak256)."""
    payload = {
        "action": action,
        "backup_id": backup_id,
        "env": env,
        "nonce": nonce,
    }
    return bytes(Web3.keccak(_canonical_json_bytes(payload)))


def compute_outcome_hash(
    action_hash: bytes,
    deleted_content_sha256: str,
    status: str = "DELETED",
) -> bytes:
    """Deterministik outcomeHash (32 bayt keccak256)."""
    if len(action_hash) != 32:
        raise ValueError(f"action_hash must be 32 bytes, got {len(action_hash)}")
    payload = {
        "action_hash": "0x" + action_hash.hex(),
        "deleted_content_sha256": deleted_content_sha256,
        "status": status,
    }
    return bytes(Web3.keccak(_canonical_json_bytes(payload)))


class ApprovalBackend(Protocol):
    """Onay backend'leri icin ortak arayuz."""

    @property
    def model_name(self) -> str:
        ...

    def get_policy(self) -> PolicyConfig:
        ...

    def create_request(self, requester: str, action_hash: bytes) -> tuple[int, TxReceiptInfo]:
        ...

    def vote_request(self, actor: str, request_id: int, vote: VoteType) -> TxReceiptInfo:
        ...

    def get_request(self, request_id: int) -> RequestRecord:
        ...

    def verify_executable(self, request_id: int, expected_action_hash: bytes) -> bool:
        ...

    def mark_executed(self, executor: str, request_id: int, outcome_hash: bytes) -> TxReceiptInfo:
        ...

    def get_audit_events(self) -> list[AuditEvent]:
        ...

    def get_storage_size_bytes(self) -> int:
        ...
