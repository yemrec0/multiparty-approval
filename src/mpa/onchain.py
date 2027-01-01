from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import solcx
from eth_tester import EthereumTester, PyEVMBackend
from web3 import Web3
from web3.logs import DISCARD
from web3.providers.eth_tester import EthereumTesterProvider

from mpa.core import (
    DEFAULT_T_EXEC,
    DEFAULT_T_EXPIRE,
    DEFAULT_T_WAIT,
    ActionEnvelope,
    AuditEvent,
    ExecutionResult,
    PolicyConfig,
    PolicyProposal,
    RequestRecord,
    RequestStatus,
    SimClock,
    SyntheticBackupStore,
    TxResult,
    VoteType,
    compute_outcome_hash,
)

SOLC_VERSION = "0.8.28"
EVM_VERSION = "paris"

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_CONTRACT_PATH = _PROJECT_ROOT / "contracts" / "MultiPartyApproval.sol"
_ZERO_BYTES32 = b"\x00" * 32

_STATUS_MAP = {
    0: RequestStatus.PENDING,
    1: RequestStatus.APPROVED,
    2: RequestStatus.DENIED,
    3: RequestStatus.EXPIRED,
    4: RequestStatus.STALE,
    5: RequestStatus.EXECUTED,
}

_EVENT_NAMES = (
    "PolicyInitialized",
    "RequestCreated",
    "RequestVoted",
    "RequestApproved",
    "RequestDenied",
    "RequestExpired",
    "RequestMarkedStale",
    "RequestExecuted",
    "PolicyProposed",
    "PolicyProposalVoted",
    "PolicyUpdated",
)

_COMPILED_CACHE: dict[str, tuple[list[dict[str, Any]], str]] = {}


def _find_solc_binary() -> Path | None:
    exe = "solc.exe" if os.name == "nt" else "solc"
    env_bin = os.environ.get("SOLCX_BINARY_PATH")
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p
        cand = p / f"solc-v{SOLC_VERSION}" / exe
        if cand.is_file():
            return cand

    local_bin = _PROJECT_ROOT / ".venv" / "solcx" / f"solc-v{SOLC_VERSION}" / exe
    if local_bin.is_file():
        return local_bin

    try:
        return Path(solcx.get_executable(SOLC_VERSION))
    except Exception:
        return None


def compile_contract(contract_path: Path | None = None) -> tuple[list[dict[str, Any]], str]:
    target = (contract_path or _CONTRACT_PATH).resolve()
    key = str(target)
    if key in _COMPILED_CACHE:
        return _COMPILED_CACHE[key]

    source = target.read_text(encoding="utf-8")
    kwargs: dict[str, Any] = {
        "output_values": ["abi", "bin"],
        "evm_version": EVM_VERSION,
        "optimize": True,
        "optimize_runs": 200,
    }
    solc_bin = _find_solc_binary()
    if solc_bin is not None:
        kwargs["solc_binary"] = solc_bin
    else:
        kwargs["solc_version"] = SOLC_VERSION

    compiled = solcx.compile_source(source, **kwargs)
    contract_key = next((k for k in compiled if k.endswith(":MultiPartyApproval")), None)
    if contract_key is None:
        raise RuntimeError(f"MultiPartyApproval bulunamadi: {target}")

    info = compiled[contract_key]
    res = (info["abi"], info["bin"])
    _COMPILED_CACHE[key] = res
    return res


def _revert_reason(exc: Exception) -> str:
    msg = str(exc)
    for pat in (
        r"execution reverted:\s*([A-Z0-9_]+)",
        r"revert\s+([A-Z0-9_]+)",
        r"'([A-Z][A-Z0-9_]{2,})'",
        r'"([A-Z][A-Z0-9_]{2,})"',
    ):
        m = re.search(pat, msg)
        if m:
            return m.group(1)
    return msg[:120]


def _json_safe(val: Any) -> Any:
    if isinstance(val, (bytes, bytearray)):
        return "0x" + bytes(val).hex()
    if isinstance(val, (list, tuple)):
        return [_json_safe(v) for v in val]
    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    return val


class OnChainBackend:
    """Yerel py-evm (eth-tester) uzerinde MultiPartyApproval sozlesmesini calistirir."""

    model_name = "onchain"

    def __init__(
        self,
        clock: SimClock | None = None,
        t_wait: int = DEFAULT_T_WAIT,
        t_expire: int = DEFAULT_T_EXPIRE,
        t_exec: int = DEFAULT_T_EXEC,
        contract_path: Path | None = None,
    ) -> None:
        self.tester = EthereumTester(PyEVMBackend())
        self.w3 = Web3(EthereumTesterProvider(self.tester))

        genesis_ts = int(self.w3.eth.get_block("latest")["timestamp"])
        if clock is None:
            self.clock = SimClock(start_time=genesis_ts + 10)
        else:
            self.clock = clock
            if self.clock.now() <= genesis_ts:
                self.clock.set_time(genesis_ts + 10)

        self._sync_evm_time(self.clock.now())
        self.clock.register_hook(self._sync_evm_time)

        addrs = list(self.w3.eth.accounts)
        self.accounts: dict[str, str] = {
            "R": addrs[0],
            "A": addrs[1],
            "B": addrs[2],
            "C": addrs[3],
            "D": addrs[4],
            "E": addrs[5],
            "X": addrs[6],
            "F": addrs[7],
            "ADMIN": addrs[8],
        }

        self.abi, self.bytecode = compile_contract(contract_path)
        self._events: list[AuditEvent] = []
        self._storage_bytes = 0
        self.gas_log: list[tuple[str, int]] = []

        factory = self.w3.eth.contract(abi=self.abi, bytecode=self.bytecode)
        t0 = time.perf_counter()
        tx_hash = factory.constructor(
            [self.accounts["A"], self.accounts["B"], self.accounts["C"]],
            self.accounts["D"],
            self.accounts["E"],
            int(t_wait),
            int(t_expire),
            int(t_exec),
        ).transact({"from": self.accounts["ADMIN"]})
        rcpt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
        wall_ms = (time.perf_counter() - t0) * 1000.0

        self.contract_address = rcpt["contractAddress"]
        self.contract = self.w3.eth.contract(address=self.contract_address, abi=self.abi)
        self.deploy_gas_used = int(rcpt["gasUsed"])
        self.gas_log.append(("deploy", self.deploy_gas_used))

        blk_ts = int(self.w3.eth.get_block(rcpt["blockNumber"])["timestamp"])
        if blk_ts > self.clock.now():
            self.clock._now = blk_ts

        delta = self._record_events(rcpt, self.accounts["ADMIN"])
        self.deploy_receipt = TxResult(True, self.deploy_gas_used, delta, blk_ts, wall_ms)

    def _sync_evm_time(self, ts: int) -> None:
        latest = int(self.w3.eth.get_block("latest")["timestamp"])
        if ts > latest:
            self.tester.time_travel(ts)

    def _record_events(self, receipt: Any, fallback_actor: str) -> int:
        gas_used = int(receipt["gasUsed"])
        added = 0
        for name in _EVENT_NAMES:
            try:
                logs = getattr(self.contract.events, name)().process_receipt(receipt, errors=DISCARD)
            except Exception:
                continue
            for log in logs:
                args = _json_safe(dict(log["args"]))
                actor = str(
                    args.get("requester")
                    or args.get("voter")
                    or args.get("executor")
                    or args.get("proposer")
                    or args.get("caller")
                    or fallback_actor
                )
                entity_id = int(
                    args.get("requestId")
                    or args.get("proposalId")
                    or args.get("version")
                    or args.get("newVersion")
                    or 0
                )
                ts = int(
                    args.get("timestamp")
                    or args.get("approvedAt")
                    or args.get("executedAt")
                    or self.clock.now()
                )
                ev = AuditEvent(
                    index=len(self._events) + 1,
                    event_type=name,
                    timestamp=ts,
                    actor=actor,
                    entity_id=entity_id,
                    payload=args,
                    gas_used=gas_used,
                )
                self._events.append(ev)
                added += len(json.dumps({"event": name, "args": args}, sort_keys=True).encode("utf-8"))
        self._storage_bytes += added
        return added

    def _send(self, fn: Any, sender: str, label: str) -> tuple[TxResult, Any | None]:
        self._sync_evm_time(self.clock.now())
        t0 = time.perf_counter()
        try:
            tx_hash = fn.transact({"from": sender})
            rcpt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
            wall_ms = (time.perf_counter() - t0) * 1000.0
            gas = int(rcpt["gasUsed"])
            self.gas_log.append((label, gas))
            blk_ts = int(self.w3.eth.get_block(rcpt["blockNumber"])["timestamp"])
            if blk_ts > self.clock.now():
                self.clock._now = blk_ts
            delta = self._record_events(rcpt, sender)
            return TxResult(True, gas, delta, blk_ts, wall_ms), rcpt
        except Exception as exc:
            wall_ms = (time.perf_counter() - t0) * 1000.0
            return TxResult(False, 0, 0, self.clock.now(), wall_ms, _revert_reason(exc)), None

    def get_policy(self) -> PolicyConfig:
        p = self.contract.functions.getPolicy().call()
        return PolicyConfig(int(p[0]), (p[1][0], p[1][1], p[1][2]), p[2], int(p[3]), int(p[4]), int(p[5]))

    def create_request(self, requester: str, action_hash: bytes) -> tuple[int, TxResult]:
        res, rcpt = self._send(self.contract.functions.createRequest(action_hash), requester, "createRequest")
        if not res.success or rcpt is None:
            return 0, res
        logs = self.contract.events.RequestCreated().process_receipt(rcpt)
        return int(logs[0]["args"]["requestId"]), res

    def vote_request(self, actor: str, request_id: int, vote: VoteType) -> TxResult:
        v = 0 if vote == VoteType.APPROVE else 1
        res, _ = self._send(self.contract.functions.voteRequest(int(request_id), v), actor, "voteRequest")
        return res

    def expire_request(self, caller: str, request_id: int) -> TxResult:
        res, _ = self._send(self.contract.functions.expireRequest(int(request_id)), caller, "expireRequest")
        return res

    def mark_stale(self, caller: str, request_id: int) -> TxResult:
        res, _ = self._send(self.contract.functions.markStale(int(request_id)), caller, "markStale")
        return res

    def get_request(self, request_id: int) -> RequestRecord:
        r = self.contract.functions.getRequest(int(request_id)).call()
        out_raw = bytes(r[12])
        return RequestRecord(
            request_id=int(r[0]),
            action_hash=bytes(r[1]),
            requester=str(r[2]),
            policy_version=int(r[3]),
            status=_STATUS_MAP[int(r[4])],
            is_emergency=bool(r[5]),
            created_at=int(r[6]),
            approved_at=int(r[7]) if int(r[7]) > 0 else None,
            executed_at=int(r[8]) if int(r[8]) > 0 else None,
            primary_approvals=int(r[9]),
            primary_rejections=int(r[10]),
            backup_approved=bool(r[11]),
            outcome_hash=None if out_raw == _ZERO_BYTES32 else out_raw,
            t_wait=int(r[13]),
            t_expire=int(r[14]),
            t_exec=int(r[15]),
        )

    def verify_executable(self, request_id: int, expected_action_hash: bytes) -> bool:
        self._sync_evm_time(self.clock.now())
        return bool(
            self.contract.functions.verifyExecutable(int(request_id), expected_action_hash).call(
                block_identifier="pending"
            )
        )

    def mark_executed(self, executor: str, request_id: int, outcome_hash: bytes) -> TxResult:
        res, _ = self._send(
            self.contract.functions.markExecuted(int(request_id), outcome_hash),
            executor,
            "markExecuted",
        )
        return res

    def propose_policy(
        self,
        proposer: str,
        new_primaries: tuple[str, str, str],
        new_backup: str,
        new_t_wait: int,
        new_t_expire: int,
        new_t_exec: int,
    ) -> tuple[int, TxResult]:
        res, rcpt = self._send(
            self.contract.functions.proposePolicy(
                list(new_primaries), new_backup, int(new_t_wait), int(new_t_expire), int(new_t_exec)
            ),
            proposer,
            "proposePolicy",
        )
        if not res.success or rcpt is None:
            return 0, res
        logs = self.contract.events.PolicyProposed().process_receipt(rcpt)
        return int(logs[0]["args"]["proposalId"]), res

    def vote_policy(self, actor: str, proposal_id: int) -> TxResult:
        res, _ = self._send(self.contract.functions.votePolicy(int(proposal_id)), actor, "votePolicy")
        return res

    def get_policy_proposal(self, proposal_id: int) -> PolicyProposal:
        p = self.contract.functions.getPolicyProposal(int(proposal_id)).call()
        return PolicyProposal(
            proposal_id=int(p[0]),
            proposer=str(p[1]),
            base_policy_version=int(p[2]),
            new_primaries=(p[3][0], p[3][1], p[3][2]),
            new_backup=str(p[4]),
            new_t_wait=int(p[5]),
            new_t_expire=int(p[6]),
            new_t_exec=int(p[7]),
            approvals=int(p[8]),
            applied=bool(p[9]),
            stale=bool(p[10]),
            created_at=int(p[11]),
        )

    def get_audit_events(self) -> list[AuditEvent]:
        return list(self._events)

    def get_storage_size_bytes(self) -> int:
        return self._storage_bytes


def execute_request(
    backend: Any,
    store: SyntheticBackupStore,
    request_id: int,
    envelope: ActionEnvelope,
    executor_addr: str | None = None,
) -> ExecutionResult:
    """Onayli bir talebi dogrular, sentetik yedegi siler ve Executed olarak isaretler."""
    action_hash = envelope.action_hash()
    if not backend.verify_executable(request_id, action_hash):
        return ExecutionResult(False, "NOT_EXECUTABLE")
    if not store.exists(envelope.backup_id):
        return ExecutionResult(False, "BACKUP_ALREADY_DELETED")

    digest = store.delete_backup(envelope.backup_id, deleted_at=backend.clock.now())
    outcome_hash = compute_outcome_hash(action_hash, digest)
    actor = executor_addr or backend.accounts["E"]
    rcpt = backend.mark_executed(actor, request_id, outcome_hash)
    if not rcpt.success:
        return ExecutionResult(False, rcpt.error or "MARK_EXECUTED_FAILED", outcome_hash, rcpt)
    return ExecutionResult(True, "EXECUTED", outcome_hash, rcpt)
