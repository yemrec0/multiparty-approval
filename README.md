# Multi-Party Approval

Yüksek yetkili yedek silme işlemleri için 2-of-3 onay mekanizması prototipi.
Yerel `py-evm` üzerinde çalışan Solidity sözleşmesi ile normal (2-of-3), acil yol (1 birincil + 1 yedek onaylayıcı) ve politika güncelleme akışlarını destekler.

## Kurulum

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Demo

```powershell
.venv\Scripts\python.exe scripts/demo.py --mode normal
.venv\Scripts\python.exe scripts/demo.py --mode emergency
```
