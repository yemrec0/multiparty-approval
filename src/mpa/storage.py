from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from pathlib import Path


@dataclass
class BackupItem:
    backup_id: str
    content_sha256: str
    size_bytes: int
    exists: bool = True
    deleted_at: int | None = None
    deleted_out_of_band: bool = False


class SyntheticBackupStore:
    """Sabit seed ile deterministik üretilen izole sentetik test yedeği deposu.

    Gerçek kullanıcı veya sistem dosyalarına asla dokunmaz; `base_dir` verilirse
    yalnızca o izole dizinde küçük sentetik `.bak` dosyaları tutar.
    """

    def __init__(
        self,
        seed: int = 42,
        count: int = 5,
        base_dir: Path | None = None,
        payload_size: int = 256,
    ) -> None:
        if count < 1:
            raise ValueError("count must be >= 1")
        if payload_size < 1:
            raise ValueError("payload_size must be >= 1")

        self.seed = int(seed)
        self.base_dir = Path(base_dir) if base_dir is not None else None
        if self.base_dir is not None:
            self.base_dir.mkdir(parents=True, exist_ok=True)

        rng = random.Random(self.seed)
        self._items: dict[str, BackupItem] = {}
        self._payloads: dict[str, bytes] = {}

        for i in range(count):
            backup_id = f"backup-{i:03d}"
            payload = rng.randbytes(payload_size)
            digest = hashlib.sha256(payload).hexdigest()
            self._payloads[backup_id] = payload
            self._items[backup_id] = BackupItem(
                backup_id=backup_id,
                content_sha256=digest,
                size_bytes=len(payload),
                exists=True,
                deleted_at=None,
                deleted_out_of_band=False,
            )
            if self.base_dir is not None:
                (self.base_dir / f"{backup_id}.bak").write_bytes(payload)

    def list_backups(self) -> list[BackupItem]:
        return [self._items[k] for k in sorted(self._items)]

    def get_backup(self, backup_id: str) -> BackupItem:
        if backup_id not in self._items:
            raise KeyError(f"Unknown synthetic backup_id: {backup_id}")
        return self._items[backup_id]

    def exists(self, backup_id: str) -> bool:
        return self.get_backup(backup_id).exists

    def delete_backup(self, backup_id: str, deleted_at: int | None = None) -> str:
        item = self.get_backup(backup_id)
        if not item.exists:
            raise RuntimeError(f"Backup already deleted: {backup_id}")
        item.exists = False
        item.deleted_at = deleted_at
        if self.base_dir is not None:
            p = self.base_dir / f"{backup_id}.bak"
            if p.exists():
                p.unlink()
        return item.content_sha256

    def out_of_band_delete(self, backup_id: str, deleted_at: int | None = None) -> str:
        """S6 senaryosu: Defter kaydı olmadan doğrudan depodan silme simülasyonu."""
        digest = self.delete_backup(backup_id, deleted_at=deleted_at)
        self._items[backup_id].deleted_out_of_band = True
        return digest

    def deleted_backup_ids(self) -> set[str]:
        return {k for k, v in self._items.items() if not v.exists}

    def active_backup_ids(self) -> set[str]:
        return {k for k, v in self._items.items() if v.exists}
