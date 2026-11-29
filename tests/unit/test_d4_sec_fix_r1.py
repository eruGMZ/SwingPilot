"""D4-SEC-FIX-R1: regresiones deterministas y sintéticas de las carreras de sistema de archivos (SEC-R1-01..03).

Todos los objetivos son archivos sintéticos en directorios temporales aislados. Cada carrera se fuerza
sustituyendo el objeto exactamente en la ventana comprobación→uso mediante un gancho en os.open/os.chmod que no
depende de si la implementación usa el nombre o un descriptor (sirve también para mostrar el defecto previo)."""
import os
import stat
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from swingpilot.research import snapshot as SN  # noqa: E402
from swingpilot.research.snapshot import SealingError, SnapshotError  # noqa: E402

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="el sellado 0o000 requiere un usuario no root")
MODE = lambda p: stat.S_IMODE(os.stat(p).st_mode)  # noqa: E731
OPENERS = [SN.open_regular_file, SN.open_sealed_regular_file]


def _decoy(tmp_path, mode=0o640):
    d = tmp_path / "ext"
    d.mkdir()
    f = d / "decoy.bin"
    f.write_bytes(b"EXTERNAL-DECOY")
    os.chmod(f, mode)
    return f


def _sealed(tmp_path, content=b"legit-bytes"):
    snap = tmp_path / "snap"
    snap.mkdir()
    f = snap / "context.parquet"
    f.write_bytes(content)
    os.chmod(f, 0)
    return snap, f


def _decoy_intact(f, mode=0o640):
    assert MODE(f) == mode and f.read_bytes() == b"EXTERNAL-DECOY"


def _hook_chmod(monkeypatch, n_call, action):
    """Ejecuta `action` justo antes de la n-ésima llamada a os.chmod (1 = desbloqueo, 2 = re-sellado)."""
    real, calls = os.chmod, []

    def chmod(*a, **k):
        calls.append(a)
        if len(calls) == n_call:
            action()
        return real(*a, **k)
    monkeypatch.setattr(os, "chmod", chmod)


def _swap_to_hardlink(name_path, decoy):
    def act():
        os.unlink(name_path)
        os.link(decoy, name_path)
    return act


# --- SEC-R1-01: sustitución por hardlink antes del desbloqueo y durante el re-sellado -----------------
@pytest.mark.parametrize("n_call", [1, 2], ids=["before-unseal", "before-reseal"])
def test_sec_r1_01_hardlink_substitution_never_changes_decoy(tmp_path, monkeypatch, n_call):
    decoy = _decoy(tmp_path)
    snap, f = _sealed(tmp_path)
    _hook_chmod(monkeypatch, n_call, _swap_to_hardlink(f, decoy))
    try:
        SN.open_sealed_regular_file(f)
    except SnapshotError:
        pass
    monkeypatch.undo()
    _decoy_intact(decoy)


def test_sec_r1_01_file_replaced_by_regular_decoy_copy_is_untouched(tmp_path, monkeypatch):
    decoy = _decoy(tmp_path)
    snap, f = _sealed(tmp_path)

    def swap():
        os.unlink(f)
        f.write_bytes(b"EXTERNAL-DECOY")
        os.chmod(f, 0o640)
    _hook_chmod(monkeypatch, 2, swap)             # sustituye justo antes del re-sellado
    SN.open_sealed_regular_file(f)
    monkeypatch.undo()
    assert MODE(f) == 0o640 and f.read_bytes() == b"EXTERNAL-DECOY"   # el sustituto no se toca


# --- SEC-R1-03: enforce_sealing --------------------------------------------------------------------
@pytest.mark.filterwarnings("ignore::swingpilot.research.snapshot.SealingWarning")
def test_sec_r1_03_enforce_sealing_substitution_does_not_touch_decoy(tmp_path, monkeypatch):
    decoy = _decoy(tmp_path)
    snap, f = _sealed(tmp_path)
    os.chmod(f, 0o600)                            # modo erróneo: enforce_sealing debe re-sellar
    _hook_chmod(monkeypatch, 1, _swap_to_hardlink(f, decoy))
    try:
        SN.enforce_sealing(snap, {"context": {"file": "context.parquet"}})
    except SealingError:
        pass
    monkeypatch.undo()
    _decoy_intact(decoy)


def test_sec_r1_03_enforce_sealing_reseals_valid_file(tmp_path):
    snap, f = _sealed(tmp_path)
    os.chmod(f, 0o600)
    with pytest.warns(SN.SealingWarning):
        assert SN.enforce_sealing(snap, {"context": {"file": "context.parquet"}})
    assert MODE(f) == 0


# --- SEC-R1-02: sustitución de directorios intermedios / del directorio de snapshot -----------------
@pytest.mark.parametrize("opener", OPENERS, ids=["plain", "sealed"])
def test_sec_r1_02_intermediate_directory_swap_cannot_redirect(tmp_path, monkeypatch, opener):
    base = tmp_path
    (base / "a" / "snap").mkdir(parents=True)
    (base / "x" / "snap").mkdir(parents=True)
    (base / "a" / "snap" / "f").write_bytes(b"LEGIT")
    (base / "x" / "snap" / "f").write_bytes(b"EXTERNAL")
    os.chmod(base / "a" / "snap" / "f", 0 if opener is SN.open_sealed_regular_file else 0o600)
    os.chmod(base / "x" / "snap" / "f", 0o600)
    real, fired = os.open, []

    def swap_open(p, *a, **k):
        if not fired and os.fsdecode(p) in ("snap", str(base / "a" / "snap")):
            fired.append(1)                       # tras validar `a`, se sustituye por un enlace a otro árbol
            os.rename(base / "a", base / "a_old")
            (base / "a").symlink_to(base / "x")
        return real(p, *a, **k)
    monkeypatch.setattr(os, "open", swap_open)
    try:
        data = opener(base / "a" / "snap" / "f")
        assert data == b"LEGIT"                   # si lee, solo el objeto validado, nunca el externo
    except SnapshotError:
        pass
    monkeypatch.undo()
    assert fired and (base / "x" / "snap" / "f").read_bytes() == b"EXTERNAL" and MODE(base / "x" / "snap" / "f") == 0o600


@pytest.mark.parametrize("opener", OPENERS, ids=["plain", "sealed"])
def test_sec_r1_02_snapshot_directory_swap_after_validation(tmp_path, monkeypatch, opener):
    snap = tmp_path / "snap"
    snap.mkdir()
    (snap / "f").write_bytes(b"LEGIT")
    os.chmod(snap / "f", 0 if opener is SN.open_sealed_regular_file else 0o600)
    ext = tmp_path / "ext"
    ext.mkdir()
    (ext / "f").write_bytes(b"EXTERNAL")
    os.chmod(ext / "f", 0o640)
    real, fired = os.open, []

    def swap_open(p, flags=0, *a, **k):
        if not fired and os.fsdecode(p) == "f" and k.get("dir_fd") is not None:   # apertura del archivo bajo el dir validado
            fired.append(1)
            os.rename(snap, tmp_path / "snap_old")
            snap.symlink_to(ext)
        return real(p, flags, *a, **k)
    monkeypatch.setattr(os, "open", swap_open)
    try:
        assert opener(snap / "f") == b"LEGIT"
    except SnapshotError:
        pass
    monkeypatch.undo()
    assert (ext / "f").read_bytes() == b"EXTERNAL" and MODE(ext / "f") == 0o640


# --- controles estáticos (preservados de la implementación previa) ----------------------------------
def _static(kind, tmp_path):
    snap, f = _sealed(tmp_path)
    decoy = _decoy(tmp_path)
    os.chmod(snap, 0o700)
    os.chmod(f, 0o600)
    f.unlink()
    if kind == "symlink":
        f.symlink_to(decoy)
    elif kind == "dangling":
        f.symlink_to(tmp_path / "missing")
    elif kind == "hardlink":
        os.link(decoy, f)
    elif kind == "fifo":
        os.mkfifo(f)
    elif kind == "dir-symlink":
        f.write_bytes(b"x")
        real = tmp_path / "real"
        snap.rename(real)
        snap.symlink_to(real)
        return snap / "context.parquet", snap, decoy
    elif kind == "mid-symlink":
        f.write_bytes(b"x")
        (tmp_path / "lnk").symlink_to(snap)
        return tmp_path / "lnk" / "context.parquet", tmp_path / "lnk", decoy
    return f, snap, decoy


@pytest.mark.parametrize("kind", ["symlink", "dangling", "hardlink", "fifo", "dir-symlink", "mid-symlink"])
@pytest.mark.parametrize("opener", OPENERS, ids=["plain", "sealed"])
def test_static_unsafe_objects_rejected_and_decoy_unchanged(tmp_path, kind, opener):
    f, _, decoy = _static(kind, tmp_path)
    with pytest.raises(SnapshotError):
        opener(f)
    _decoy_intact(decoy)


@pytest.mark.parametrize("kind", ["symlink", "dangling", "hardlink", "fifo", "dir-symlink"])
def test_static_unsafe_objects_rejected_by_enforce_sealing(tmp_path, kind):
    f, d, decoy = _static(kind, tmp_path)
    with pytest.raises(SealingError):
        SN.enforce_sealing(d, {"context": {"file": "context.parquet"}})
    _decoy_intact(decoy)


# --- acceso legítimo sin root, restauración y descriptores ------------------------------------------
def _nfds():
    return len(os.listdir("/proc/self/fd"))


def test_legitimate_sealed_read_non_root_restores_0o000_and_unauthorized_open_fails(tmp_path):
    snap, f = _sealed(tmp_path)
    with pytest.raises(PermissionError):
        open(f, "rb")
    assert SN.open_sealed_regular_file(f) == b"legit-bytes"
    assert MODE(f) == 0
    with pytest.raises(PermissionError):
        open(f, "rb")


def test_restoration_and_no_fd_leak_on_read_failure_and_success(tmp_path, monkeypatch):
    snap, f = _sealed(tmp_path)
    n0 = _nfds()
    SN.open_sealed_regular_file(f)
    assert _nfds() == n0
    real = os.read
    monkeypatch.setattr(os, "read", lambda *a: (_ for _ in ()).throw(OSError("fallo de lectura")))
    with pytest.raises(SnapshotError):
        SN.open_sealed_regular_file(f)
    monkeypatch.setattr(os, "read", real)
    assert MODE(f) == 0 and _nfds() == n0
    for static in ("symlink", "hardlink", "fifo"):          # rutas de rechazo tampoco filtran descriptores
        (tmp_path / static).mkdir()
        g, _, _ = _static(static, tmp_path / static)
        with pytest.raises(SnapshotError):
            SN.open_sealed_regular_file(g)
    assert _nfds() == n0


def test_fd_mechanism_unavailable_fails_closed(tmp_path, monkeypatch):
    snap, f = _sealed(tmp_path)
    monkeypatch.setattr(os.path, "isdir", lambda p: False)
    with pytest.raises(SnapshotError, match="descriptor"):
        SN.open_sealed_regular_file(f)
    assert MODE(f) == 0
