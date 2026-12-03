"""T-017: uso della GPU nel log quando una chiamata LLM è lenta. nvidia-smi è iniettato, nessun processo reale."""
import subprocess
from types import SimpleNamespace

from adapters.gpu_probe import log_gpu_usage


def test_logs_usage_and_process_names_without_paths(caplog):
    out = {"--query-gpu": "97 %, 3900 MiB, 4096 MiB\n",
           "--query-compute-apps": "C:\\Users\\nome\\game.exe\n[Insufficient Permissions]\nD:\\ollama.exe\n"}

    def run(cmd, **kw):
        assert kw["timeout"] <= 10
        return SimpleNamespace(stdout=next(v for k, v in out.items() if cmd[1].startswith(k)))
    log_gpu_usage(run=run)
    [rec] = caplog.records
    assert rec.levelname == "WARNING"
    msg = rec.getMessage()
    assert "97 %, 3900 MiB, 4096 MiB" in msg and "game.exe" in msg and "ollama.exe" in msg
    assert "nome" not in msg and "\\" not in msg  # solo il nome del programma, niente cartelle dell'utente


def test_never_raises_without_nvidia_smi(caplog):
    for exc in (FileNotFoundError("nvidia-smi"), subprocess.TimeoutExpired("nvidia-smi", 5)):
        def run(cmd, exc=exc, **kw):
            raise exc
        log_gpu_usage(run=run)
    assert len(caplog.records) == 2 and all("non disponibile" in r.getMessage() for r in caplog.records)
