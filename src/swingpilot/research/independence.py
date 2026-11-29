"""Independencia prospectiva, comprobaciones V1–V8 por etapa y clasificación de elegibilidad
(CR-023 §C.9, §D.3, §D.4, §D.8; bloque B4).

Solo lectura y sin Git: no escribe en el registro ni en el almacén, no lee datos de mercado, no consume
particiones y no abre el acceso final por sí mismo.
Clasificación C2: *metodológica* (`METHOD`) frente a *técnica* (`TECH`, Fail-Closed). Cualquier
excepción inesperada es técnica. La parte documental de V6/V7 solo comprueba existencia y sintaxis de
la referencia (§C.9); su validez la acredita el propietario.
"""
from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from pathlib import Path

from . import boundary as B
from . import snapshot as S
from .experiments import valid_experiment_id
from .prereg_store import PreregStoreError
from .preregistration import (PreregistrationError, _deviation_shape_error, _preregistered_sha, _read, _replay,
                              confirmatory_status)

INDEPENDENT, CONTAMINATED, INDETERMINATE = "INDEPENDENT_AS_DECLARED", "CONTAMINATED", "INDETERMINATE"
ELIGIBLE, NOT_ELIGIBLE, UNDETERMINABLE = "ELIGIBLE", "NOT_ELIGIBLE", "UNDETERMINABLE"
OK, NA, METHOD, TECH = "OK", "NA", "METHOD", "TECH"

_HEX, _I, _D = r"[0-9a-f]{64}", r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", r"[0-9]{4}-[0-9]{2}-[0-9]{2}T00:00:00Z"
_FRONTERA = re.compile(rf"AUTORIZA: FRONTERA (EXP-[0-9]{{4}}) SHA256=({_HEX}) B=({_D})", re.ASCII)
_PUBLICACION = re.compile(rf"AUTORIZA: PUBLICACION (EXP-[0-9]{{4}}) SHA256=({_HEX}) B=({_D}) "
                          rf"P=({_I}|NONE) RESULTADO=(VALIDA|INVALIDA)", re.ASCII)
_DEC_REF = re.compile(r"DEC-[0-9]{3}_[A-Za-z0-9_.-]+\.md", re.ASCII)

# Matriz de §C.9 (R = requerida). "V4pre"/"V4post" por etapa (C1); "V1b" = V1 completa (publicación), "V1a" = cita del hash.
STAGES = {
    "ET-1": ("V2", "V7m"),
    "ET-2": ("V1a", "V2", "V3", "V8"),
    "ET-3": ("V1b",),
    "ET-4": ("V1b", "V2", "V3", "V4pre", "V8"),
    "ET-5": ("V1b", "V2", "V3", "V4pre", "V5", "V6", "V7m", "V7d", "V8"),
    "ET-6": ("V2", "V3", "V4pre", "V5", "V8"),
    "ET-7": ("V2", "V3", "V4post", "V5", "V8"),
    "ET-8": ("V1b", "V2", "V3", "V4post", "V5", "V6", "V7m", "V7d", "V8"),
    "ET-9": ("V2", "V3", "V4post", "V5", "V8", "V9"),
    "ET-10": ("V2", "V3", "V4post", "V5", "V8", "V9"),
}
_LIBERACION = re.compile(rf"AUTORIZA: LIBERACION (EXP-[0-9]{{4}}/(?:OOS|LOCKBOX)) SHA256=({_HEX})", re.ASCII)
_ATESTACION = re.compile(rf"AUTORIZA: ATESTACION (EXP-[0-9]{{4}}/(?:OOS|LOCKBOX)) (SNAP-[0-9]{{4}}) SHA256=({_HEX}) "
                         rf"V1=CONFIRMADA V6=CONFIRMADA V7=CONFIRMADA", re.ASCII)
_APROBACION = re.compile(rf"AUTORIZA: APROBACION (EXP-[0-9]{{4}}) SHA256=({_HEX}) OOS=({_HEX}) LOCKBOX=({_HEX}) "
                         rf"V1=CONFIRMADA V6=CONFIRMADA V7=CONFIRMADA", re.ASCII)
_REINTENTO = re.compile(rf"AUTORIZA: REINTENTO (EXP-[0-9]{{4}}/LOCKBOX) EVIDENCIA=({_HEX})", re.ASCII)
_DISPOSICION = re.compile(r"AUTORIZA: DISPOSICION (EXP-[0-9]{4}/LOCKBOX) INCONCLUSIVE", re.ASCII)


class _Fail(Exception):
    def __init__(self, nature: str, why: str):
        super().__init__(why)
        self.nature, self.why = nature, why


def _tech(why):
    raise _Fail(TECH, why)


def _meth(why):
    raise _Fail(METHOD, why)


# --- contexto del experimento (solo lectura) ---------------------------------------------------------

def _context(registry, store, eid) -> dict:
    """PREREGISTERED, contenido verificado en el almacén (V2) y frontera confirmatoria. TECH si falla."""
    try:
        records, exps = _read(registry)
        sha = _preregistered_sha(registry, eid)
        pre = [h for h in exps[eid]["history"] if h.get("kind") == "TRANSITION" and h.get("to") == "PREREGISTERED"][0]
        if store is None:
            _tech("sin almacén de preregistros")
        content = store.verify_cited(eid, sha)
    except _Fail:
        raise
    except PreregStoreError as exc:
        _tech(f"V2: contenido del preregistro no recuperable o con hash distinto: {exc}")
    except Exception as exc:
        _tech(f"registro o almacén ilegible, corrupto o incoherente: {exc!r}")
    ib = content.get("independence_boundary")
    if content.get("experiment_id") != eid or B.boundary_class(ib) != B.CONFIRMATORY or B.boundary_error(ib):
        _tech("independence_boundary ausente, mal formado o no confirmatorio")
    cls = (pre.get("evidence") or {}).get("independence_class")
    if cls != B.CONFIRMATORY:
        _tech("la clase de independencia congelada no es CONFIRMATORY")
    try:
        lines = registry._load()[0]                 # líneas exactas (bytes) para el SHA-256 del consumo y de APPROVED
    except Exception as exc:
        _tech(f"registro ilegible: {exc!r}")
    if len(lines) != len(records):
        _tech("el registro cambió durante la lectura (líneas ≠ registros)")
    return {"records": records, "lines": lines, "sha": sha, "content": content, "ib": ib, "pre_at": pre.get("at_utc")}


def _check_manifest(ctx, eid, manifest, window_id=None) -> None:
    """V5 (parte mecánica, sobre el manifiesto en memoria; la verificación física de archivos es de B6)."""
    if not isinstance(manifest, dict):
        _tech("V5: manifiesto de evaluación ausente")
    try:
        S.validate_manifest(manifest)
    except Exception as exc:
        _tech(f"V5: manifiesto no válido: {exc}")
    if (manifest.get("exclusion_policy") or {}).get("policy_id") != "NONE":      # CR-026: evaluación = NONE, nunca C3
        _tech("V5: una snapshot de evaluación debe declarar la política de exclusión NONE")
    wins, wid = B.windows(ctx["ib"], eid), manifest.get("window_id")
    snap = ctx["content"]["snapshot"]
    if manifest.get("kind") != S.KIND_EVALUATION or wid not in wins or (window_id and wid != window_id):
        _tech("V5: kind o window_id del manifiesto incoherentes con el preregistro")
    start, end = wins[wid]
    if (manifest["window"]["start_ms"], manifest["window"]["end_exclusive_ms"]) != (B.to_ms(start), B.to_ms(end)):
        _tech("V5: los límites de la ventana del manifiesto no son los del preregistro")
    dev = manifest["development_snapshot"]
    if (dev["snapshot_id"], dev["train_val_sha256"]) != (snap["snapshot_id"], snap["train_val_sha256"]) \
            or manifest["d_dev"] != snap["d_dev"]:
        _tech("V5: la snapshot de desarrollo o D_dev del manifiesto no coinciden con el preregistro")


# --- independence_status (D.4) -----------------------------------------------------------------------

def independence_assessment(registry, store, experiment_id: str, *, manifest: dict | None = None) -> tuple[str, str]:
    """(estado, motivo). Función común de §D.4; sin efectos. Fail-Closed: todo fallo → INDETERMINATE."""
    try:
        ctx = _context(registry, store, experiment_id)
        _replay(registry, experiment_id)              # valida todas las DEVIATION (forma, cronología, hash)
        if manifest is not None:
            _check_manifest(ctx, experiment_id, manifest)
        own = list(B.windows(ctx["ib"], experiment_id).values())
        for r in ctx["records"]:
            if isinstance(r, dict) and r.get("kind") == "DEVIATION" and r.get("field") == "independence_boundary":
                ws = B.windows(r["old"], r["experiment_id"])
                for wid in r["new"]["contaminated_window_ids"]:
                    s, e = ws[wid]
                    if any(s < oe and os_ < e for os_, oe in own):
                        return CONTAMINATED, f"DEVIATION {r['deviation_id']} contamina {wid}"
        return INDEPENDENT, ""
    except _Fail as f:
        return INDETERMINATE, f.why
    except Exception as exc:
        return INDETERMINATE, f"fallo de evidencia: {exc!r}"


def independence_status(registry, store, experiment_id: str, *, manifest: dict | None = None) -> str:
    return independence_assessment(registry, store, experiment_id, manifest=manifest)[0]


# --- autorizaciones documentales del propietario (B5: C.7.3 y C.6.5) ---------------------------------

def owner_lines(decisions_dir, kind: str, rx, eid: str) -> list[tuple]:
    """Grupos de las líneas `AUTORIZA: <kind> ...` de `DEC-*.md` que nombran al experimento. Gramática
    estricta (`fullmatch`, ASCII); una línea que lo nombra y no la cumple → TECH (sin reparación)."""
    out = []
    try:
        for path in sorted(Path(decisions_dir).glob("DEC-*.md")):
            for line in path.read_bytes().decode("utf-8").split("\n"):
                if not line.strip().startswith(f"AUTORIZA: {kind}"):
                    continue
                m = rx.fullmatch(line)
                if m and m.group(1).split("/")[0] == eid:
                    out.append(m.groups())
                elif not m and eid in line:
                    _tech(f"{kind}: línea mal formada en {path.name}")
    except _Fail:
        raise
    except Exception as exc:
        _tech(f"{kind}: documentos de decisión ilegibles: {exc!r}")
    return out


def released_windows(decisions_dir, eid: str, sha: str) -> set[str]:
    """Ventanas liberadas por el propietario (C.7.3). La línea debe citar el SHA-256 del preregistro
    congelado; una liberación con otro hash → TECH. Una ventana liberada nunca vuelve a evaluarse."""
    rel = owner_lines(decisions_dir, "LIBERACION", _LIBERACION, eid)
    if any(h != sha for _, h in rel):
        _tech("LIBERACION: el SHA-256 citado no es el del preregistro congelado")
    return {w for w, _ in rel}


# --- V1: declaración de frontera y atestación de publicación -----------------------------------------

def _decision_lines(decisions_dir, eid, with_pub=True) -> tuple[list, list]:
    """Líneas FRONTERA/PUBLICACION del experimento en todo `DEC-*.md`. Una línea que lo nombra y no
    cumple la gramática estricta → TECH (sin reparación)."""
    front, pub = [], []
    try:
        for path in sorted(Path(decisions_dir).glob("DEC-*.md")):
            for line in path.read_bytes().decode("utf-8").split("\n"):
                for kind, rx, out in (("FRONTERA", _FRONTERA, front), ("PUBLICACION", _PUBLICACION, pub)):
                    if kind == "PUBLICACION" and not with_pub:    # ET-2 solo exige la cita del SHA-256
                        continue
                    if line.strip().startswith(f"AUTORIZA: {kind}"):
                        m = rx.fullmatch(line)
                        if m:
                            if m.group(1) == eid:
                                out.append(m.groups())
                        elif eid in line:
                            _tech(f"V1: línea {kind} mal formada en {path.name}")
    except _Fail:
        raise
    except Exception as exc:
        _tech(f"V1: documentos de decisión ilegibles: {exc!r}")
    return front, pub


def _v1(ctx, eid, decisions_dir, full) -> None:
    front, pub = _decision_lines(decisions_dir, eid, full)
    if len(front) != 1:
        _tech(f"V1: se exige exactamente una línea FRONTERA de {eid} (hay {len(front)})")
    _, fsha, fb = front[0]
    if fsha != ctx["sha"] or fb != ctx["ib"]["B"]:
        _tech("V1: la declaración de frontera no coincide con el SHA-256 o con B del preregistro")
    if not full:
        return
    if len(pub) != 1:
        _tech(f"V1: se exige exactamente una atestación PUBLICACION de {eid} (hay {len(pub)})")
    _, psha, pb, p, res = pub[0]
    if (psha, pb) != (fsha, fb):
        _tech("V1: la atestación de publicación no coincide con la declaración de frontera")
    b = B.parse_midnight(fb)
    if p == "NONE":
        if res != "INVALIDA":
            _tech("V1: P=NONE con RESULTADO=VALIDA es incoherente")
        _meth("V1: el propietario atestigua que la publicación nunca ocurrió")
    pt = B.parse_instant(p)
    if pt is None or B.parse_instant(ctx["pre_at"]) is None or pt < B.parse_instant(ctx["pre_at"]):
        _tech("V1: P ausente, mal formado o anterior a PREREGISTERED")
    ok = pt + timedelta(hours=24) <= b
    if res == "VALIDA" and not ok or res == "INVALIDA" and ok:
        _tech("V1: RESULTADO incoherente con P + 24 h ≤ B")
    if res == "INVALIDA":
        _meth("V1: publicada con menos de 24 h de antelación a B (frontera inválida)")


# --- V3, V4, V6, V7 ----------------------------------------------------------------------------------

def _no_release(ctx, eid, ddir) -> None:
    if ddir is None:
        _tech("RELEASE: sin directorio de decisiones")
    rel = released_windows(ddir, eid, ctx["sha"])
    if rel:
        _meth(f"C.7.3: ventana(s) liberada(s) por el propietario, inelegible(s) para evaluación: {sorted(rel)}")


def _v3(registry, eid) -> None:
    devs = _replay(registry, eid)
    if devs:
        _meth(f"V3: DEVIATION posterior a PREREGISTERED: {[d['deviation_id'] for d in devs]}")


def resolve_window(ctx, eid, manifest_dir, window_id, *, require_target=True, validate_target=True) -> tuple[dict | None, dict[str, list[dict]]]:
    """Resolvedor de solo lectura snapshot→ventana (decisión 3). Valida todos los manifiestos de `manifest_dir`
    (stem = `snapshot_id`; ilegible o inválido → TECH), exige exactamente un manifiesto `evaluation` de
    `window_id` (V5 sobre él) y resuelve cada `PARTITION_CONSUMED` por su `snapshot_id` a `experiment_id/PARTICIÓN`
    (discrepancia, o huérfano de la ventana objetivo → TECH). Devuelve (manifiesto, consumos por ventana).
    Todo fallo es técnico (Fail-Closed); `PARTITION_CONSUMED` conserva su forma. `require_target=False` (solo
    ET-4: el manifiesto aún no existe) exige 0 manifiestos de la ventana en lugar de 1 y omite V5."""
    if manifest_dir is None or not Path(manifest_dir).is_dir():
        _tech("V4: sin directorio de manifiestos")
    if not (isinstance(window_id, str) and window_id.startswith(f"{eid}/")):
        _tech("V4: ventana objetivo ausente o ajena al experimento")
    by_snap, found = {}, []
    for path in sorted(Path(manifest_dir).glob("*.json")):
        try:
            m = S.load_manifest(path)
        except Exception as exc:
            _tech(f"V4: manifiesto ilegible o inválido {path.name}: {exc!r}")
        if m["snapshot_id"] != path.stem:
            _tech(f"V4: el snapshot_id del manifiesto no es su nombre de archivo ({path.name})")
        by_snap[m["snapshot_id"]] = m
        if m.get("kind") == S.KIND_EVALUATION and m.get("window_id") == window_id:
            found.append(m)
    if len(found) != (1 if require_target else 0):
        _tech(f"V4: manifiestos evaluation de {window_id}: hay {len(found)}, se exige {1 if require_target else 0}")
    target = found[0] if found else None
    if target is not None and validate_target:
        _check_manifest(ctx, eid, target, window_id)
    part = window_id.rsplit("/", 1)[-1].lower()
    consumed: dict[str, list[dict]] = {}
    for r in ctx["records"]:
        if not (isinstance(r, dict) and r.get("kind") == "PARTITION_CONSUMED"):
            continue
        rec_win = f"{r.get('experiment_id')}/{str(r.get('partition')).upper()}"
        m = by_snap.get(r.get("snapshot_id"))
        if m is None:
            if r.get("experiment_id") == eid and str(r.get("partition")).lower() == part:
                _tech(f"V4: consumo huérfano de {rec_win}: su manifiesto no existe")
            continue
        if m.get("kind") != S.KIND_EVALUATION or m.get("window_id") != rec_win:
            _tech(f"V4: el consumo de {r.get('snapshot_id')} no coincide con la ventana de su manifiesto")
        consumed.setdefault(rec_win, []).append(r)
    return target, consumed


def _v4(ctx, eid, manifest, post, decision_ref, manifest_dir=None, window_id=None, *, et4=False) -> None:
    """V4 a nivel de ventana (decisión 3). Todas las denegaciones son técnicas (C2)."""
    wid = window_id or (manifest.get("window_id") if isinstance(manifest, dict) else None)
    target, consumed = resolve_window(ctx, eid, manifest_dir, wid, require_target=not et4)
    if not et4 and manifest is not None and manifest != target:
        _tech("V4: el manifiesto aportado no es el manifiesto resuelto de la ventana")
    cons, oos_done = consumed.get(wid, []), bool(consumed.get(f"{eid}/OOS"))
    lockbox = wid.endswith("/LOCKBOX")
    if not post:                                       # V4-pre
        if cons:
            _tech("V4-pre: la ventana ya tiene un PARTITION_CONSUMED")
        if lockbox and not oos_done:
            _tech("V4-pre: la OOS del experimento debe consumirse antes que el LOCKBOX")
        if lockbox:
            _oos_favorable(ctx.get("records") or [], ctx.get("results"), eid)
        return
    if len(cons) != 1:
        _tech(f"V4-post: se exige exactamente un PARTITION_CONSUMED de {wid} (hay {len(cons)})")
    r = cons[0]
    if r.get("experiment_id") != eid or r.get("actor") != "propietario":
        _tech("V4-post: el consumo no es del dueño o lo consumió otro experimento")
    if not (isinstance(decision_ref, str) and decision_ref) or r.get("decision_ref") != decision_ref:
        _tech("V4-post: el decision_ref del consumo no es el de la FinalEvaluationGrant")
    if lockbox and not oos_done:
        _tech("V4-post: falta el consumo de la OOS del LOCKBOX")


def _oos_favorable(records, results, eid) -> None:
    """CR-024 B.7 (enmienda de V4-pre del LOCKBOX): OOS favorable autoritativo releído del registro y de la
    evidencia (nunca de la memoria del proceso). Sin almacén, no favorable o incoherente → técnico."""
    from .experiments import RegistryCorruptError, authoritative_favorable
    try:
        ok = authoritative_favorable(records, results, eid, "oos")
    except RegistryCorruptError as exc:
        _tech(f"V4-pre: resultado OOS incoherente ({exc})")
    if not ok:
        _tech("V4-pre: el LOCKBOX exige un OOS favorable autoritativo persistido (CR-024 B.7)")


def results_for(registry):
    """Almacén de resultados del registro, o None si no es localizable (→ V4-pre del LOCKBOX deniega)."""
    from .result_store import ResultStoreError, for_registry
    try:
        return for_registry(registry)
    except ResultStoreError:
        return None


def consumption_error(records, manifest_dir, snapshot_id, partition, eid, results=None) -> str | None:
    """Comprobación bajo bloqueo del consumo (B6.4): manifiesto único de la ventana y de esta snapshot,
    ninguna consumición previa de la ventana (V4-pre) y OOS consumida antes que LOCKBOX. Solo lectura;
    cualquier fallo → texto (Fail-Closed). V5 completo y V1–V8 son de elegibilidad, no de esta comprobación."""
    wid = f"{eid}/{str(partition).upper()}"
    try:
        target, consumed = resolve_window({"records": records}, eid, manifest_dir, wid, validate_target=False)
        if target["snapshot_id"] != snapshot_id:
            _tech("V4: la snapshot no es el manifiesto único de la ventana")
        if consumed.get(wid):
            _tech("V4-pre: la ventana ya tiene un PARTITION_CONSUMED")
        if wid.endswith("/LOCKBOX") and not consumed.get(f"{eid}/OOS"):
            _tech("V4-pre: la OOS del experimento debe consumirse antes que el LOCKBOX")
        if wid.endswith("/LOCKBOX"):
            _oos_favorable(records, results, eid)
    except _Fail as f:
        return f.why
    except Exception as exc:
        return f"fallo interno: {exc!r}"
    return None


def _attestation_lines(decisions_dir, window: str) -> list[tuple]:
    """Líneas `AUTORIZA: ATESTACION` de la ventana en todo `DEC-*.md`: (documento, SNAP, SHA256). Gramática
    estricta (`fullmatch`); una línea que nombra la ventana y no la cumple → TECH. Sin reparación."""
    out = []
    try:
        for path in sorted(Path(decisions_dir).glob("DEC-*.md")):
            for line in path.read_bytes().decode("utf-8").split("\n"):
                if not line.startswith("AUTORIZA: ATESTACION"):
                    continue
                m = _ATESTACION.fullmatch(line)
                if m and m.group(1) == window:
                    out.append((path.name, m.group(2), m.group(3)))
                elif not m and window in line:
                    _tech(f"V6/V7: línea ATESTACION mal formada en {path.name}")
    except _Fail:
        raise
    except Exception as exc:
        _tech(f"V6/V7: documentos de decisión ilegibles: {exc!r}")
    return out


def _v6_v7d(ctx, eid, decisions_dir, grant, manifest) -> None:
    """V6/V7 documentales (decisión 2): una única línea ATESTACION de la ventana, en el documento del
    `decision_ref` de la grant y ligada a ella (ventana, snapshot y SHA-256 del preregistro). Solo existencia,
    sintaxis y ligadura; V1 se reejecuta aparte (`_v1`)."""
    if decisions_dir is None:
        _tech("V6/V7: sin directorio de decisiones")
    ref = getattr(grant, "decision_ref", None)
    if getattr(grant, "experiment_id", None) != eid or not (isinstance(ref, str) and _DEC_REF.fullmatch(ref)):
        _tech("V6/V7: FinalEvaluationGrant ausente o con decision_ref inválido")
    if not (Path(decisions_dir) / ref).is_file():
        _tech("V6/V7: el documento del decision_ref de la grant no existe")
    window = manifest.get("window_id") if isinstance(manifest, dict) else None
    if not isinstance(window, str) or window != f"{eid}/{str(getattr(grant, 'partition', '')).upper()}":
        _tech("V6/V7: la ventana del manifiesto no es la de la grant")
    lines = _attestation_lines(decisions_dir, window)
    if len(lines) != 1:
        _tech(f"V6/V7: se exige exactamente una línea ATESTACION de {window} (hay {len(lines)})")
    doc, snap, sha = lines[0]
    if doc != ref:
        _tech("V6/V7: la línea ATESTACION no consta en el documento del decision_ref de la grant")
    if snap != getattr(grant, "snapshot_id", None) or sha != ctx["sha"]:
        _tech("V6/V7: la línea ATESTACION no está ligada a la snapshot de la grant o al preregistro congelado")


def _approval_lines(decisions_dir, eid: str) -> list[tuple]:
    """Líneas `AUTORIZA: APROBACION` del experimento en todo `DEC-*.md`: (documento, SHA256, OOS, LOCKBOX).
    Gramática estricta (`fullmatch`, ASCII); una línea que nombra el experimento y no la cumple → TECH."""
    out = []
    try:
        for path in sorted(Path(decisions_dir).glob("DEC-*.md")):
            for line in path.read_bytes().decode("utf-8").split("\n"):
                if not line.strip().startswith("AUTORIZA: APROBACION"):
                    continue
                m = _APROBACION.fullmatch(line)
                if m and m.group(1) == eid:
                    out.append((path.name, *m.groups()[1:], hashlib.sha256(line.encode("utf-8")).hexdigest()))
                elif not m and eid in line:
                    _tech(f"APROBACION: línea mal formada en {path.name}")
    except _Fail:
        raise
    except Exception as exc:
        _tech(f"APROBACION: documentos de decisión ilegibles: {exc!r}")
    return out


def _approval(ctx, eid, ddir, approval_ref) -> dict:
    """ET-8 (CR-023 decisión 5 + CR-024 B.8): una única línea APROBACION del experimento, en el documento del
    `decision_ref` de la aprobación, ligada al preregistro congelado y a los `evaluation_hash` autoritativos de
    OOS y LOCKBOX (marcador = SHA-256 de la evidencia, favorable, V4-post). Sin anulaciones. Todo fallo → TECH."""
    if ddir is None:
        _tech("APROBACION: sin directorio de decisiones")
    if not (isinstance(approval_ref, str) and _DEC_REF.fullmatch(approval_ref)) or not (Path(ddir) / approval_ref).is_file():
        _tech("APROBACION: decision_ref de la aprobación ausente, inválido o inexistente")
    lines = _approval_lines(ddir, eid)
    if len(lines) != 1:
        _tech(f"APROBACION: se exige exactamente una línea de {eid} (hay {len(lines)})")
    doc, sha, hashes = lines[0][0], lines[0][1], {"oos": lines[0][2], "lockbox": lines[0][3]}
    if doc != approval_ref:
        _tech("APROBACION: la línea no consta en el documento del decision_ref de la aprobación")
    if sha != ctx["sha"]:
        _tech("APROBACION: el SHA-256 citado no es el del preregistro congelado")
    results, records = ctx.get("results"), ctx["records"]
    ev = {}
    for part, h in hashes.items():
        ev[part], _ = verify_result_evidence(records, results, eid, part, prereg_sha=ctx["sha"], cited_hash=h,
                                             lines=ctx["lines"], label="APROBACION")
    if ev["oos"] == ev["lockbox"]:
        _tech("APROBACION: los evaluation_hash de OOS y LOCKBOX deben ser distintos")
    return {"schema": 1, "prereg_sha256": ctx["sha"], "oos_evaluation_hash": ev["oos"],
            "lockbox_evaluation_hash": ev["lockbox"], "attestation_sha256": lines[0][4]}


def verify_result_evidence(records, store, eid, partition, *, prereg_sha, lines, cited_hash=None, label="APROBACION"):
    """CR-025 B.3 (módulo compartido, extraído de ET-8): marcador único (copia idéntica = el mismo), evidencia con
    SHA-256 = `evaluation_hash`, `prereg_sha256` vigente, favorable autoritativo y V4-post (consumo único del
    dueño, con `consumed_line_sha256` = SHA-256 de su línea cruda). Devuelve `(evaluation_hash, consumo)`; todo fallo → TECH. `cited_hash` (si se da) = el citado."""
    from .experiments import RESULT_KIND, ExperimentRegistry, RegistryCorruptError, authoritative_favorable
    part = partition
    if store is None:
        _tech(f"{label}: sin almacén de resultados")
    marks = [r for r in records if r.get("kind") == RESULT_KIND and r.get("experiment_id") == eid
             and r.get("partition") == part]
    cons = [r for r in records if r.get("kind") == "PARTITION_CONSUMED" and r.get("experiment_id") == eid
            and r.get("partition") == part]
    marks = [m for i, m in enumerate(marks) if m not in marks[:i]]     # CR-024 B.5: copia idéntica = el mismo
    if len(marks) != 1:
        _tech(f"{label}: se exige exactamente un resultado persistido de {part} (hay {len(marks)})")
    m = marks[0]
    try:
        ExperimentRegistry.verify_window_result(m, store)         # evidencia: SHA-256 = evaluation_hash
        favorable = authoritative_favorable(records, store, eid, part)
    except RegistryCorruptError as exc:
        _tech(f"{label}: resultado {part} no verificable ({exc})")
    h = m.get("evaluation_hash")
    if (cited_hash is not None and h != cited_hash) or m.get("prereg_sha256") != prereg_sha:
        _tech(f"{label}: el hash de {part} citado no es el del resultado persistido o su preregistro difiere")
    if not favorable:
        _tech(f"{label}: el resultado autoritativo de {part} no es favorable")
    if len(cons) != 1 or cons[0].get("actor") != "propietario":
        _tech(f"{label}: V4-post de {part}: se exige exactamente un consumo autorizado del dueño")
    if len(lines) != len(records):
        _tech(f"{label}: líneas crudas del registro incoherentes con los registros")
    idx = next(i for i, r in enumerate(records) if r is cons[0])
    if m.get("consumed_line_sha256") != hashlib.sha256(lines[idx]).hexdigest():
        _tech(f"{label}: consumed_line_sha256 de {part} no es el SHA-256 de la línea PARTITION_CONSUMED")
    return h, cons[0]


HISTORICAL_APPROVALS: frozenset = frozenset()   # CR-025 B.5: SHA-256 de la línea TRANSITION→APPROVED; vacío en v1.13


def _v9(ctx, registry, eid, ddir):
    """CR-025 V9: integridad autoritativa ligada a la aprobación (solo lectura). Devuelve "HISTORICAL" si la línea
    APPROVED está en `HISTORICAL_APPROVALS`; None si OK; todo fallo → TECH (nunca METHOD)."""
    from .experiments import RESULT_KIND, _approval_binding_ok
    records, lines, results = ctx["records"], ctx["lines"], ctx.get("results")
    if registry.experiments().get(eid, {}).get("state") != "APPROVED":
        _tech("V9: el experimento no está en APPROVED")
    appr = [i for i, r in enumerate(records) if r.get("kind") == "TRANSITION" and r.get("experiment_id") == eid
            and r.get("to") == "APPROVED"]
    if len(appr) != 1:
        _tech(f"V9: se exige exactamente una transición APPROVED (hay {len(appr)})")
    ai = appr[0]
    if hashlib.sha256(lines[ai]).hexdigest() in HISTORICAL_APPROVALS:
        return "HISTORICAL"
    ev = records[ai].get("evidence")
    b = ev.get("approval_binding") if isinstance(ev, dict) else None
    if not _approval_binding_ok(b):
        _tech("V9: approval_binding ausente o inválida y APPROVED fuera de HISTORICAL_APPROVALS")
    if b["prereg_sha256"] != ctx["sha"]:
        _tech("V9: prereg_sha256 de la ligadura no es el del preregistro congelado")
    for part, key in (("oos", "oos_evaluation_hash"), ("lockbox", "lockbox_evaluation_hash")):
        verify_result_evidence(records, results, eid, part, prereg_sha=b["prereg_sha256"], cited_hash=b[key],
                               lines=lines, label="V9")

    def at(kind, part):
        return [i for i, r in enumerate(records) if r.get("kind") == kind and r.get("experiment_id") == eid
                and r.get("partition") == part]
    c = {p: at("PARTITION_CONSUMED", p) for p in ("oos", "lockbox")}
    m = {p: at(RESULT_KIND, p) for p in ("oos", "lockbox")}
    if not (c["oos"][0] < m["oos"][0] and c["lockbox"][0] < m["lockbox"][0] and max(m["oos"]) < c["lockbox"][0]
            and max(m["lockbox"]) < ai):
        _tech("V9: orden de eventos inválido (consumo < marcador; OOS completo < consumo LOCKBOX; LOCKBOX < APPROVED)")
    ref = ev.get("decision_ref")
    _, why = registry._decision_text(ref)
    if why:
        _tech(f"V9: documento de la aprobación no verificable ({why})")
    # FIX-E (QA-C3-01): la atestación se lee SOLO del directorio autoritativo del registro (el mismo de
    # `_decision_text`); un `decisions_dir` aportado por quien llama no puede ocultar una atestación alterada.
    adir = getattr(registry, "decisions_dir", None)
    if adir is None:
        _tech("V9: el registro no tiene directorio de decisiones autoritativo")
    al = _approval_lines(adir, eid)
    if len(al) != 1 or al[0][0] != ref:
        _tech("V9: se exige exactamente una línea APROBACION del experimento, en el documento de la aprobación")
    _, sha, oos, lb, line_sha = al[0]
    if line_sha != b["attestation_sha256"] or (sha, oos, lb) != (b["prereg_sha256"], b["oos_evaluation_hash"],
                                                                  b["lockbox_evaluation_hash"]):
        _tech("V9: la línea APROBACION original fue alterada o no coincide con la ligadura")
    return None


def _v7m(ctx) -> None:
    recorded = []
    for r in ctx["records"]:
        if isinstance(r, dict) and r.get("kind") == "TRANSITION" and r.get("to") == "PREREGISTERED" \
                and r.get("experiment_id") == ctx["content"]["experiment_id"]:
            break
        if isinstance(r, dict) and r.get("kind") == "DEVIATION" and r.get("field") == "independence_boundary":
            why = _deviation_shape_error(r)
            if why:
                _tech(f"V7: DEVIATION de independencia incoherente ({why})")
            recorded.append(r["deviation_id"])
    if set(ctx["ib"]["exposure_inventory"]["independence_deviation_ids"]) != set(recorded):
        _meth("V7: el inventario de exposición no cita todos los DEVIATION de independencia previos")


# --- comprobaciones por etapa y clasificación (D.8) --------------------------------------------------

def stage_checks(registry, store, experiment_id: str, stage: str, *, decisions_dir=None, manifest=None,
                 decision_ref=None, grant=None, manifest_dir=None, window_id=None, approval_ref=None, binding_out=None) -> dict:
    """Resultado de cada comprobación requerida de `stage` (§C.9): OK | METHOD | TECH. Una evidencia
    faltante es TECH (Fail-Closed). Las no aplicables no se evalúan y nunca bloquean."""
    if stage not in STAGES:
        raise ValueError(f"etapa desconocida: {stage!r}")
    eid = experiment_id
    out: dict[str, tuple[str, str]] = {}

    def run(name, fn):
        try:
            fn()
            out[name] = (OK, "")
        except _Fail as f:
            out[name] = (f.nature, f.why)
        except Exception as exc:
            out[name] = (TECH, f"fallo interno: {exc!r}")

    if not valid_experiment_id(eid):
        return {"V2": (TECH, "experimento no válido")}
    try:
        ctx = _context(registry, store, eid)
        ctx["results"] = results_for(registry)         # CR-024 B.7: lectura autoritativa del OOS
    except _Fail as f:
        ctx = None
        out["V2"] = (f.nature, f.why)
    ddir = decisions_dir if decisions_dir is not None else getattr(registry, "decisions_dir", None)
    for name in STAGES[stage]:
        if name == "V2":
            out.setdefault("V2", (OK, ""))
        elif ctx is None:
            out[name] = (TECH, "contexto del preregistro no verificable")
        elif name in ("V1a", "V1b"):
            run(name, lambda n=name: _v1(ctx, eid, ddir, n == "V1b"))
        elif name == "V3":
            run(name, lambda: _v3(registry, eid))
        elif name in ("V4pre", "V4post"):
            run(name, lambda n=name: _v4(ctx, eid, manifest, n == "V4post", decision_ref, manifest_dir, window_id,
                                          et4=stage == "ET-4"))
        elif name == "V5":
            run(name, lambda: _check_manifest(ctx, eid, manifest))
        elif name in ("V6", "V7d"):
            run(name, lambda: _v6_v7d(ctx, eid, ddir, grant, manifest))
        elif name == "V7m":
            run(name, lambda: _v7m(ctx))
        elif name == "V9":
            hist: list = []
            run(name, lambda: hist.append(_v9(ctx, registry, eid, ddir)))
            if hist and hist[0] == "HISTORICAL":
                out[name] = (OK, "HISTORICAL")
        elif name == "V8":
            st, why = independence_assessment(registry, store, eid, manifest=manifest if "V5" in STAGES[stage] else None)
            out[name] = ((OK, "") if st == INDEPENDENT else (METHOD if st == CONTAMINATED else TECH, why))
    if ctx is not None and stage in ("ET-4", "ET-5", "ET-6", "ET-7", "ET-8", "ET-9", "ET-10"):
        run("RELEASE", lambda: _no_release(ctx, eid, ddir))
    if stage == "ET-8":                                  # atestación del propietario (B8.1); sin contexto → TECH
        if ctx is None:
            out["APROBACION"] = (TECH, "contexto del preregistro no verificable")
        else:
            def _ap():
                b = _approval(ctx, eid, ddir, approval_ref)
                if binding_out is not None:
                    binding_out.update(b)
            run("APROBACION", _ap)
    return out


def eligibility(registry, store, experiment_id: str, stage: str, *, preregistration=None, selection_inputs=None,
                **ctx) -> dict:
    """Clasificación de §D.8 para ET-5..ET-10 (y ET-1..ET-4 como comprobación de etapa). Precedencia:
    cualquier condición técnica ⇒ `UNDETERMINABLE`, sin afirmar una determinación metodológica."""
    checks = stage_checks(registry, store, experiment_id, stage, **ctx)
    tech = {k: w for k, (n, w) in checks.items() if n == TECH}
    meth = {k: w for k, (n, w) in checks.items() if n == METHOD}
    confirmatory = None
    try:
        confirmatory = confirmatory_status(registry, experiment_id, preregistration=preregistration,
                                           selection_inputs=selection_inputs)["confirmatory"]
        if confirmatory is False:
            meth["confirmatory_status"] = "no confirmatorio"
    except PreregistrationError as exc:               # incluye ConfirmatoryStatusUnverifiable (nunca se certifica)
        tech["confirmatory_status"] = str(exc)
    except Exception as exc:
        tech["confirmatory_status"] = f"fallo interno: {exc!r}"
    if tech:
        return {"result": UNDETERMINABLE, "nature": "TECHNICAL", "causes": tech, "checks": checks}
    if meth:
        return {"result": NOT_ELIGIBLE, "nature": "METHODOLOGICAL", "causes": meth, "checks": checks}
    return {"result": ELIGIBLE, "nature": None, "causes": {}, "checks": checks}


# --- B8.2: comprobación vinculante de HUMAN_REVIEW → APPROVED ----------------------------------------

def build_approval_check(registry, store, windows, *, decisions_dir=None, preregistration=None,
                         selection_inputs=None):
    """`ApprovalCheck` (B8.2): lo ejecuta `ExperimentRegistry.transition` DENTRO del bloqueo. `windows` = una entrada
    por ventana final (OOS y LOCKBOX) con `grant` (`FinalEvaluationGrant` de esa ventana, con SU `decision_ref`),
    `manifest`, `manifest_dir` y `window_id`. El `decision_ref` de la aprobación es el de la evidencia de la
    transición (ya validado por `decision_ok`) y se usa solo para la línea APROBACION; nunca sustituye al de la
    grant (V4-post, V6/V7d). Exige ET-8 `ELIGIBLE` en cada ventana, con registros y evidencia releídos."""
    from .experiments import _APPROVAL_CHECK_KEY, ApprovalCheck

    def check(records, experiment_id, evidence):
        eid = experiment_id
        ref = evidence.get("decision_ref")
        by_win = {w.get("window_id"): w for w in windows}
        if len(by_win) != len(windows) or set(by_win) != {f"{eid}/OOS", f"{eid}/LOCKBOX"}:
            return "se exigen exactamente las ventanas OOS y LOCKBOX del experimento", None
        if registry.records() != records:                 # releído con _load en este mismo bloqueo
            return "el registro cambió durante la comprobación", None
        bindings = []
        for wid, w in sorted(by_win.items()):
            grant = w.get("grant")
            bout: dict = {}
            res = eligibility(registry, store, eid, "ET-8", preregistration=preregistration,
                              selection_inputs=selection_inputs, decisions_dir=decisions_dir, manifest=w.get("manifest"),
                              decision_ref=getattr(grant, "decision_ref", None), grant=grant,
                              manifest_dir=w.get("manifest_dir"), window_id=wid, approval_ref=ref,
                              binding_out=bout)
            if res["result"] != ELIGIBLE:
                return f"ET-8 {wid}: {res['result']} {res['causes']}", None
            bindings.append(bout)
        if len(bindings) != 2 or not bindings[0] or bindings[0] != bindings[1]:
            return "ET-8 no produjo una approval_binding coherente", None
        return None, bindings[0]
    return ApprovalCheck(_APPROVAL_CHECK_KEY, check, registry)


# --- B8.3: elegibilidad de promoción ML (ET-9, DEC-025 U1) ------------------------------------------

def build_promotion_check(registry, store, windows, *, decisions_dir=None, preregistration=None,
                          selection_inputs=None):
    """`PromotionCheck` (B8.3): lo ejecuta `ModelRegistry.promote` DENTRO del bloqueo del registro. Recalcula ET-9
    (sin reutilizar veredictos previos) en OOS y LOCKBOX con registros releídos; solo `ELIGIBLE` en ambas pasa.
    `windows` como en `build_approval_check`. NOT_ELIGIBLE y UNDETERMINABLE bloquean (Fail-Closed)."""
    from .experiments import _PROMOTION_CHECK_KEY, PromotionCheck

    def check(records, experiment_id):
        eid = experiment_id
        by_win = {w.get("window_id"): w for w in windows}
        if len(by_win) != len(windows) or set(by_win) != {f"{eid}/OOS", f"{eid}/LOCKBOX"}:
            return "se exigen exactamente las ventanas OOS y LOCKBOX del experimento"
        if registry.records() != records:
            return "el registro cambió durante la comprobación"
        for wid, w in sorted(by_win.items()):
            grant = w.get("grant")
            res = eligibility(registry, store, eid, "ET-9", preregistration=preregistration,
                              selection_inputs=selection_inputs, decisions_dir=decisions_dir, manifest=w.get("manifest"),
                              decision_ref=getattr(grant, "decision_ref", None), grant=grant,
                              manifest_dir=w.get("manifest_dir"), window_id=wid)
            if res["result"] != ELIGIBLE:
                return f"ET-9 {wid}: {res['result']} {res['causes']}"
        return None
    return PromotionCheck(_PROMOTION_CHECK_KEY, check, registry)
