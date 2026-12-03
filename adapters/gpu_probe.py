"""Uso della GPU nel log quando una chiamata LLM è lenta (T-017): dice chi la sta occupando. Non solleva mai."""
import logging
import subprocess
from pathlib import PureWindowsPath

log = logging.getLogger(__name__)


def log_gpu_usage(run=subprocess.run) -> None:
    def query(fields: str) -> str:
        return run(["nvidia-smi", fields, "--format=csv,noheader"], capture_output=True, text=True, timeout=5,
                   check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    try:
        gpu = query("--query-gpu=utilization.gpu,memory.used,memory.total")
        # solo il nome del programma: il percorso contiene il nome dell'utente
        apps = sorted({PureWindowsPath(p.strip()).name for p in query("--query-compute-apps=process_name").splitlines()
                       if p.strip() and not p.startswith("[")})
    except Exception as exc:
        log.warning("chiamata LLM lenta; uso della GPU non disponibile (%s)", type(exc).__name__)
        return
    log.warning("chiamata LLM lenta: GPU %s | programmi: %s", gpu, ", ".join(apps) or "nessuno")
