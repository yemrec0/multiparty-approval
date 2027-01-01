from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mpa import (
    DEFAULT_T_WAIT,
    ActionEnvelope,
    OnChainBackend,
    SimClock,
    SyntheticBackupStore,
    VoteType,
    execute_request,
)


def run_demo(mode: str = "normal") -> None:
    clock = SimClock(start_time=1_700_000_000)
    backend = OnChainBackend(clock=clock)
    store = SyntheticBackupStore(seed=42, count=3)
    env = ActionEnvelope(backup_id="backup-000", nonce=f"demo-{mode}")

    print(f"Model: {backend.model_name} | Mode: {mode} | Deploy gas: {backend.deploy_gas_used}")

    req_id, rcpt = backend.create_request(backend.accounts["R"], env.action_hash())
    assert rcpt.success, rcpt.error
    print(f"[1] Request #{req_id} olusturuldu (gas={rcpt.gas_used})")

    r1 = backend.vote_request(backend.accounts["A"], req_id, VoteType.APPROVE)
    assert r1.success, r1.error
    print(f"[2] A onayladi -> durum: {backend.get_request(req_id).status}")

    if mode == "normal":
        r2 = backend.vote_request(backend.accounts["B"], req_id, VoteType.APPROVE)
        assert r2.success, r2.error
        print(f"[3] B onayladi -> durum: {backend.get_request(req_id).status}")
    else:
        clock.advance(DEFAULT_T_WAIT)
        r2 = backend.vote_request(backend.accounts["D"], req_id, VoteType.APPROVE)
        assert r2.success, r2.error
        rec = backend.get_request(req_id)
        print(f"[3] t_wait sonrasi D (yedek) onayladi -> durum: {rec.status} (emergency={rec.is_emergency})")

    res = execute_request(backend, store, req_id, env)
    assert res.executed, res.reason
    print(f"[4] Yedek silindi -> durum: {backend.get_request(req_id).status}, kalan={len(store.active_backup_ids())}")
    print(f"Toplam olay: {len(backend.get_audit_events())}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-Party Approval demo")
    parser.add_argument("--mode", choices=("normal", "emergency"), default="normal")
    args = parser.parse_args()
    run_demo(args.mode)


if __name__ == "__main__":
    main()
