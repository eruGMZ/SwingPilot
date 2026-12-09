"""Candado de proceso mutador único (FEAT-036; O4 FEAT-026; AC-036-1).

Un solo proceso escribe en state.db / el almacén de operaciones / el exchange simulado. El candado se
toma ANTES de abrir cualquiera de esos almacenes y lo reutilizan todos los escritores del proceso
(EntryEngine ya no abre uno propio cuando recibe este). Además fija el hilo propietario: los
almacenes SQLite son de un solo hilo, y `check_thread` lo hace explícito.
"""
from __future__ import annotations

import fcntl
import threading
from pathlib import Path


class ProcessLockHeld(RuntimeError):
    """Otro proceso mutador usa el almacén de operaciones."""


class ProcessLock:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._file = open(path, "a")
        try:
            fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._file.close()
            raise ProcessLockHeld("otro proceso mutador usa el almacén de operaciones") from None
        self._thread = threading.get_ident()

    @property
    def closed(self) -> bool:
        return self._file.closed

    def check_thread(self) -> None:
        if self._file.closed:
            raise RuntimeError("candado de proceso liberado")
        if threading.get_ident() != self._thread:
            raise RuntimeError("los escritores del proceso solo operan en el hilo del candado")

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()
