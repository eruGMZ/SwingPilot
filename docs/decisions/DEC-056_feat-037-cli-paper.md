# DEC-056 — FEAT-037 CLI Paper y configuración del EvidenceProvider

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez (plan aprobado en DEC-055); decisiones técnicas del Lead.
**Origen:** FEAT-037 de `harness/plans/WP-9a_plan.md`; QA independiente («Opus decision manager», solo lectura): sin GAP-CODE, 7 OBS.
**Línea base:** `bdcc647`; DEC-038 Q51, DEC-044 Q64, DEC-051, DEC-055. **No modifica el contrato.**

## Contexto

`paper_runner.main()` era un stub. Las guardias de DEC-038 Q51 prohíben que cualquier archivo de `src/` fuera de `telegram/transport.py` referencie el transporte real o toque credenciales.

## Decisión (parámetros técnicos)

1. **CLI:** `python -m swingpilot paper run --data-dir <abs existente> --owner-id <str> --chat-id <str> --env-file <abs existente> [--evidence-config <abs json>] [--interval <float finito > 0, 30>]`. run_mode PAPER fijo; `audit_store` (`audit.db`) y `messages.db` en `data-dir`; ninguna opción selecciona Live, RESEARCH, fixtures ni `authorization_id`. Salidas: 0 correcto; 2 argumentos/configuración inválidos (incluido `--help` → 0); 3 configuración insuficiente (sin token, token en el entorno del proceso) o error de runtime. Nada se construye antes de validar.
2. **Transporte real:** fábrica `build_transport_from_file(path)` dentro de `telegram/transport.py` (CredentialVault; rechaza token en el entorno del proceso; errores `from None`, solo el nombre del tipo). La CLI no importa credenciales ni nombra el transporte real. Ninguna guardia de `tests/security/` se modificó.
3. **EvidenceProvider:** JSON con `registry_path`, `prereg_root`, `manifest_dir`, `selection_inputs` ({experiment_id: ruta}) y `decisions_dir`, **todos obligatorios y absolutos**; sin valor por defecto del repositorio (QA D-1, opción A). Ausente, ilegible, inválido o con rutas relativas → sin proveedor → ET-10 INDETERMINABLE. `--evidence-config` debe ser absoluto.
4. **Límite documentado (OBS-6):** la CLI no tiene `decision_cycle` (requiere LLM real, prohibido por DEC-045): el runtime **no decide ni entra**; el proveedor se carga y valida y solo llega al runtime si se inyecta un ciclo vía `main(decision_cycle=...)`. Obligación para cuando se autorice un ciclo de producción.
5. **Recuperación:** se elimina `contextlib.suppress`; si falla la activación de EXCHANGE_DESYNC queda `blocking_cause` explícita, `reconcile` devuelve False y reintenta, y se avisa una vez por causa. `_execute_authorized` no envía mientras haya causa pendiente (defensa en profundidad; solo reduce el riesgo).
6. **Alternativas descartadas:** listar la CLI en las guardias (a); CLI que exige transporte inyectado (c); `decisions_dir` opcional con la carpeta del repositorio.

## Aplicación

`src/swingpilot/engines/paper_cli.py`, `__main__.py`, `engines/paper_runner.py`, `telegram/transport.py`, `execution/recovery.py`; `tests/unit/test_paper_cli.py`, `test_execution_recovery.py`, `tests/integration/test_feat036_paper_cycle.py`; `feature_list.json` v1.47.0.
