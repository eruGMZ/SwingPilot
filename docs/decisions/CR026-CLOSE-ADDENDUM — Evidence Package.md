# CR026-CLOSE-ADDENDUM — Evidence Package

Baseline: f77a382  
Contract: v1.14  
Feature List: v1.26.0  
Manifest schema: v2.1.0  
Date of underlying activities: 2026-11-28

This package consolidates the Owner resolutions and substantive QA findings supplied in this conversation. It is not presented as a byte-for-byte copy of the original agent reports. Reported execution results remain attributed to their respective agents; they are not represented as newly rerun or independently reproduced here. Repository facts checked for this addendum are listed in §14.

---

# 1. Owner Authorization — CR026-QA

The Owner explicitly approved:

A. Aceptar CR026-IMPL-B como implementación funcional terminada, sin otorgar todavía acreditación independiente.

B. Aceptar la suite completa de 1,889 pruebas aprobadas, 5 omitidas y 0 fallidas, preservando las ejecuciones históricas.

C. Ratificar la incorporación de manifest_sha256 conforme a REQ-G-103 v1.14, sin migración ni compatibilidad automática, condicionada a confirmación durante QA.

D. Aceptar la verificación técnica reportada de Owner Resolution C, manteniendo pendiente su acreditación independiente.

E. Autorizar CR026-QA sobre la totalidad de CR-026, incluida la certificación independiente de la allow-list y pruebas adversariales de identidad y aislamiento.

F. Mantener las obligaciones RR-01, RR-02 y SEC-R1-04 en G6, sin ampliar unilateralmente el alcance de seguridad.

G. Autorizar Sonnet Medium, 15K tokens objetivo y cero subagentes, sin repetir por defecto la suite completa.

H. Mantener bloqueados CR026-CLOSE, correcciones funcionales adicionales, descargas reales, SNAP-0001, commit, push y D4-EXEC-R2.

The authorized activity was independent QA, using synthetic artifacts, without source-code changes, existing test modifications, real data, network access or full-suite repetition.

# 2. CR026-QA — Original Report Findings (as supplied)

Original verdict: CONDITIONAL PASS.

No functional defects were identified. Independent confirmation of the observed allow-list fields against the original profiling output was incomplete.

## 2.1 Baseline and integrity

- HEAD: f77a382.
- Pending paths: 29.
- All 29 pending-file hashes unchanged before and after QA.
- All four established evidence hashes unchanged.
- Registry: zero PREREGISTERED records.

## 2.2 Allow-list certification

Independently reproduced:

- 36 records.
- 6153 bytes.
- Exact contractual SHA-256.
- Subdigests matched the evidence document.
- 1h: 14 records.
- 4h: 21 records.
- 1d: 1 record.
- Unique and aligned opening timestamps per interval.
- expected_close_time = open_time + interval_duration_ms − 1.
- deviation_ms = reported_close_time − expected_close_time.
- All deviations negative, from −84,705,211 to −999 ms.
- open_time ≤ reported_close_time < expected_close_time.
- Opening timestamps aligned at second precision.
- No first-slot exclusions.
- Exact keys and integer numerical fields.
- Canonical serialization and ordering reproduced byte-for-byte.

The observed open_time and deviation_ms fields could not initially be independently compared with the profiling output because the auto-mode classifier denied the extraction script. The agent stopped without retrying.

No raw historical OHLCV rows were available in the allow-list. Raw-row hashes remain future build-time evidence.

## 2.3 Tests

Focused independent run: 659 passed across:

- test_cr026_impl_a
- test_cr026_impl_b
- test_ai_provider
- test_snapshot
- test_d4_sec_fix_r1
- test_d4_hardening
- test_cr023_b3_preregistration
- test_cr023_b4_independence
- test_cr021_durability
- test_qa_cr020_01

Independent adversarial probes: 11 passed.

Reported probe location:

/tmp/claude-1000/-home-erick-Documentos-Projects-SwingPilot/497ff496-abc1-4ebc-963c-d95762bafc2b/scratchpad/test_qa_probes.py

Total independent test executions reported: 670 passed.

All three validators exited 0.

The full suite was not repeated. The integrated result of 1889 passed, 5 skipped and 0 failed remains implementer-reported.

The five skipped tests were:
- Three Anthropic live tests.
- Two Binance public live tests.

All require external access and are outside CR-026's authorized no-network scope.

Root-only skip conditions did not trigger.

## 2.4 Independent adversarial findings

Coordinated raw-row tampering:

Changing raw_row_sha256 and recomputing exclusions_digest passes validate_manifest and verify_snapshot because those checks establish internal consistency. A preregistration created before the tampering rejects the altered manifest through its anchored manifest_sha256.

Exact-set tampering:

Changing reported_close_time or open_time, dropping a record or duplicating a record is rejected even if exclusions_digest is recomputed.

Malformed policy:

Missing raw_row_sha256, null or absent exclusion_policy, and changing the policy to NONE while retaining exclusions are rejected.

Strict schema:

Versions 2.0.0, 2.1, 2.1.1, 2.2.0, null and integer values are rejected. Old manifest shapes are rejected. Old preregistration shapes and shapes missing mandatory fields fail B.snapshot_error.

Unauthorized access:

A build without authorization fails without leaving a snapshot. Blank, null and non-string authorization references fail. A plain string cannot substitute for C3Authorization.

The C3 policy is rejected for evaluation, OOS, LOCKBOX, context, PAPER and LIVE.

Eligibility rules:

- E2 rejects duplicate and unordered rows.
- E3 rejects NaN and infinite OHLCV.
- E5 rejects other predicate failures and multiple failures.
- E6 rejects closing times at or beyond expected close and before open_time.
- E7 rejects first-slot and last-slot exclusions.
- E8 rejects changed values, empty allow-lists and incorrect intervals.
- Malformed rows are rejected.

## 2.5 Findings

| ID | Severity | Finding | Original disposition |
|---|---|---|---|
| QA-01 | LOW limitation | Observed-field provenance initially unconfirmed | Owner decision required |
| QA-02 | LOW limitation | raw_row_sha256 lacks independent anchoring before preregistration | Document limitation |
| QA-03 | INFO | Prior contract assumed manifest_sha256 already existed in preregistration | Owner ratification |
| QA-04 | INFO | Stale session-handoff.md header contradicts later implementation records | Resolve during closure |

## 2.6 Accreditation

DEV-A02 — E4:

- server_ms = expected − 1: REJECT.
- server_ms = expected: ACCEPT.
- server_ms = expected + 1: ACCEPT.

Strict Candle.is_closed and LIVE retain close_time < server_ms.

DEV-A03 — scanner exemption:

- Exact contractual digest exempted only in c3_policy.py.
- Same digest in another file remains detectable.
- A second 64-character literal in c3_policy.py remains detectable.
- A near-miss digest remains detectable.

Identity binding:

- Before preregistration: contractual allow-list digest and exact record set are validated.
- After preregistration: manifest_sha256, policy fields and counts are compared against recorded values.
- A missing or mismatched verified manifest hash denies access.
- No independent raw-row hash anchoring is claimed before preregistration.

REQ-G-103 interpretation:

The strict new preregistration shape is supported by v1.14. The registry contains zero PREREGISTERED records. Older shapes are rejected. No migration is required or performed.

## 2.7 Remaining obligations

- RR-01, RR-02 and SEC-R1-04 remain G6 obligations.
- P6 uncertainty assessment remains deferred to D5/D6.
- FEAT-015 remains IN_PROGRESS.
- FEAT-016 remains DONE.
- D4-EXEC-R2 remains BLOCKED.

No production code, existing tests, FEAT or gate changes were made. No network, real data, real snapshots, preregistration, OOS/LOCKBOX consumption, evidence relocation, commit or push occurred.

The QA target of 15K tokens was exceeded by an unquantified amount. The agent reported that actual usage was a multiple of the target. No exact usage figure was supplied.

The original QA findings were delivered in the report only, not written into progress.md during that activity.

---

# 3. Owner Authorization — CR026-QA-PROVENANCE

The Owner explicitly approved:

A. Aceptar el dictamen original de CR026-QA como CONDITIONAL PASS y las 670 pruebas independientes reportadas.

B. Resolver QA-01 mediante una certificación independiente focalizada de los campos observados en la evidencia histórica original.

C. Aceptar QA-02 como limitación explícita de identidad previa al preregistro, sin afirmar protección independiente absoluta.

D. Ratificar QA-03: esquema estricto de preregistro conforme a REQ-G-103, sin migración ni compatibilidad automática.

E. Resolver QA-04 durante CR026-CLOSE y registrar íntegramente el informe QA en el Harness.

F. Acreditar DEV-A02, DEV-A03 y los controles técnicos verificados independientemente.

G. Autorizar CR026-QA-PROVENANCE con Sonnet Medium, 2K tokens objetivo y cero subagentes.

H. Mantener bloqueados CR026-CLOSE, cambios funcionales, descargas reales, commit, push y D4-EXEC-R2 hasta nuevas autorizaciones.

The authorized read was limited to line 264 of:

~/.claude/projects/-home-erick-Documentos-Projects-SwingPilot/21eed4f3-6cd5-41cf-ac64-3bedf1d8d90c.jsonl

No classifier bypass, permission changes or alternative unauthorized access was permitted.

# 4. CR026-QA-PROVENANCE — Supplementary Report

Disposition: BLOCKED.

Line 264 was an 83-byte JSON record of type atis-latch, with keys atis, sessionId and type.

It contained no C3 listing, open_time or deviation information.

The transcript contained 302 lines.

The agent stopped without searching other lines.

Extraction method: sed -n 264p, parsed in memory with python3 -I. Only the byte count, record type and keys were reported.

Observed records extracted: 0.

Allow-list structural integrity remained verified.

Session independence was only partially confirmed:
- QA session: 497ff496-abc1-4ebc-963c-d95762bafc2b.
- IMPL-B session identifier unavailable.

The agent reported that the separate A–H authorization record was absent from its supplied brief. It relied on the explicit instruction authorizing the specific source read.

All 29 pending-file hashes and four evidence hashes remained unchanged.

No functional tests, file modifications, network access, other transcript reads, commit or push occurred.

QA-01 remained unresolved. CONDITIONAL PASS was retained.

---

# 5. Owner Authorization — CR026-QA-PROVENANCE-R1

The Owner explicitly approved:

A. Aceptar el resultado BLOCKED de CR026-QA-PROVENANCE, preservando QA-01 abierto.

B. Autorizar una búsqueda acotada exclusivamente dentro de la transcripción original para localizar el resultado del perfil C3.

C. Permitir el procesamiento en memoria y la comparación determinista, sin divulgar contenido ajeno a los campos autorizados.

D. Exigir la comprobación de independencia del QA mediante metadatos autorizados o evidencia aportada por el propietario.

E. Autorizar CR026-QA-PROVENANCE-R1 con Sonnet Medium, 1K tokens objetivo y cero subagentes.

F. Mantener CONDITIONAL PASS mientras alguna condición permanezca sin acreditar y conservar todos los bloqueos operativos.

The expanded authorization applied exclusively to the same profiling transcript. No unrelated transcript access, classifier bypass, complete transcript disclosure, file modification or network access was authorized.

# 6. CR026-QA-PROVENANCE-R1 — Supplementary Report

Disposition: provenance verified, independence not verified.

## 6.1 Source and extraction

The original profiling tool result was identified at line 265 of:

21eed4f3-6cd5-41cf-ac64-3bedf1d8d90c.jsonl

The earlier reference to line 264 was incorrect.

A bounded scan of that file for tool results mentioning C3 and deviation found only line 265.

The tool-result text was parsed in memory without printing complete transcript lines.

For each anomaly cluster:
- Interval was obtained from its section header.
- Opening time was derived from the cluster start timestamp.
- deviation_ms was obtained from the deviation key.

All 36 clusters had n=1, a single start/end time and one deviation. Pairing was unambiguous.

## 6.2 Observed and derived evidence

Observed fields:
- interval
- open_time
- deviation_ms

Derived fields:
- expected_close_time = open_time + interval_duration_ms − 1
- reported_close_time = expected_close_time + deviation_ms
- reason_code = C3_EARLY_CLOSE

All six fields matched every allow-list record.

| Interval | Expected | Matched |
|---|---:|---:|
| 1d | 1 | 1 |
| 4h | 21 | 21 |
| 1h | 14 | 14 |
| Total | 36 | 36 |

Missing records: 0.
Unexpected records: 0.
Discrepancies: 0.
Duplicate interval/open_time keys: 0.

The contractual allow-list SHA-256 matched exactly.

## 6.3 Independence

The QA session identifier was known from its scratchpad path:

497ff496-abc1-4ebc-963c-d95762bafc2b

IMPL-B session metadata remained unavailable to the agent.

Consequently, provenance was verified but full PASS was not yet recommended.

The agent again reported that the separate A–F authorization record was absent from its brief. It relied on the explicit source-search instruction.

HEAD remained f77a382. All 29 pending-file hashes and all four evidence hashes remained unchanged.

No functional tests, file modifications, network access, unrelated transcript access, commit or push occurred.

---

# 7. Owner Session Attestation

The Owner subsequently supplied:

CR026-IMPL-B:
54cd5bb8-87a2-4fbc-93ae-1f940655901d

CR026-QA:
497ff496-abc1-4ebc-963c-d95762bafc2b

Source: the Owner checked an earlier independent Claude Code session using /status.

Both UUIDs are distinct.

The association of each UUID with its activity and session independence is Owner-attested. It is not presented as an independent inspection of the original session metadata.

The previously outstanding independence condition was accepted as satisfied by the Owner.

---

# 8. Owner Authorization — CR026-CLOSE

The Owner explicitly approved:

A. Aceptar la acreditación de independencia mediante los identificadores de sesión obtenidos por el propietario con /status.

B. Acreditar la procedencia de los 36 registros de la allow-list y cerrar QA-01.

C. Aprobar la disposición final PASS de CR026-QA, preservando el dictamen histórico CONDITIONAL PASS y su resolución posterior.

D. Conservar QA-02 como limitación aceptada, QA-03 como ratificada y las obligaciones pendientes de G6 y D5/D6.

E. Resolver QA-04 y corregir el localizador histórico de la línea 264 a la 265 durante la consolidación documental.

F. Autorizar exclusivamente CR026-CLOSE con Sonnet Medium, 2K tokens objetivo y cero subagentes.

G. Mantener FEAT-015 IN_PROGRESS, FEAT-016 DONE y todos los gates sin cambios.

H. Mantener bloqueados commit, push, descargas reales, SNAP-0001 y D4-EXEC-R2 hasta revisar la consolidación.

The Owner expressly authorized documentary consolidation, closure of QA-01 and QA-04, traceable evidence-locator correction, registration of authorizations and QA results, four evidence hashes, three validators and final inventory.

No functional or contractual changes, functional tests, transcript access, network, real downloads, snapshots, real preregistration, OOS/LOCKBOX consumption, FEAT/gate changes, evidence relocation, commit or push were authorized.

# 9. CR026-CLOSE — Execution Report

CR026-CLOSE was executed as documentation only.

Final QA disposition recorded: PASS — OWNER APPROVED.

Historical CONDITIONAL PASS and BLOCKED results were preserved.

- QA-01: CLOSED.
- QA-02: ACCEPTED LIMITATION.
- QA-03: RATIFIED.
- QA-04: RESOLVED.

The stale session-handoff.md header was superseded while preserving the old entry.

The profiling evidence locator was corrected from line 264 to line 265 through a traceable correction and new §6 in d4_profile_evidence.md.

Only three documents changed:
- progress.md
- session-handoff.md
- implementation/d4_profile_evidence.md

The other 26 pending paths retained identical hashes.

All three validators exited 0.
All four evidence hashes remained unchanged.

However, the original A–H resolutions and complete QA reports had not been supplied to the agent. The agent recorded only the available instructions, findings and verdict history.

This resulted in the following proposed documentary omissions:

DOC-C01: incomplete authorization record.
DOC-C02: incomplete original QA report.
DOC-C03: incomplete supplementary provenance reports.

These are documentary omissions, not functional defects.

These were omissions in the original CR026-CLOSE record. The resolutions and QA findings available in the conversation are consolidated in this addendum. This does not claim to reproduce the original agent reports byte-for-byte or to create new source evidence.

---

# 10. Established Evidence Hashes

Candidate allow-list:

Path: implementation/d4_profile_c3_allowlist_candidate.jsonl

SHA-256:
0f251a400f1535ed483032d098865f4c937a5f0fa1d31d513482203de973c3dd

Experiment registry:

Path: research/experiments/registry.jsonl

SHA-256:
07efad206971a8efd0467f94961268bf6b04ba4391cc22610387bb4cec665e4b

R1 diagnostic:

Path: var/diagnostics/d4/D4-20261128T072921Z-26823e2c.jsonl

SHA-256:
a19aae54c0bd1598e2a1c908002350d9bd82270de012bc9203fc3384dcf0bc7d

> **Correction (CR026-R1-LOCATOR-CORRECTION, 2026-11-29):** the path above is retained as the historical locator at the time of this package. Following the Owner-authorized relocation, the authoritative archived path is `var/incident_evidence/D4-EXEC-02/D4-20261128T072921Z-26823e2c.jsonl`. SHA-256 unchanged and re-verified: `a19aae54c0bd1598e2a1c908002350d9bd82270de012bc9203fc3384dcf0bc7d`. The file is ignored by Git (`.gitignore:46`, `var/`).

First execution incident:

Path: var/incident_evidence/D4-EXEC-01/D4-20261128T071515Z-16d792d0.jsonl

SHA-256:
24c7dd7581bbd28c37f519718ec72f173bd91e6c4e02fbb21ff6e0b48d23eb12

Allow-list interval subdigests:

1h:
d48f24d763d6df37ca69d6816ff12f4b48536170057e5692f8f58c16b999d56a

4h:
a381e357e175893d148de746a2b1deec90a7fbef03769d8ccec61c5728d4dc0f

1d:
72009e259af720d8154329a52b469ee2c7860162ac00e13a5a604832a92d7480

---

# 11. Consolidated Historical Test Results

| Activity | Passed | Failed | Skipped | Evidence classification |
|---|---:|---:|---:|---|
| IMPL-A initial full suite | 1844 | 29 | 5 | Implementer-reported |
| IMPL-A subsequent snapshot regression | 158 | 0 | Not reported | Implementer-reported |
| IMPL-A-FIX focused regression | 335 | 0 | Not reported | Implementer-reported |
| IMPL-B preliminary unit-directory run | 1848 | 18 | Not reported | Implementer-reported |
| IMPL-B final full suite | 1889 | 0 | 5 | Implementer-reported |
| CR026-QA focused tests | 659 | 0 | Not reported | Independent QA-reported |
| CR026-QA adversarial probes | 11 | 0 | Not reported | Independent QA-reported |

The initial 29 IMPL-A failures and 18 preliminary IMPL-B failures were attributed to outdated fixtures and subsequently corrected.

No new full-suite run occurred during QA or documentary closure.

Do not add these counts together as unique tests.

Token overruns for CONTRACT, IMPL-A, IMPL-B and QA remain unquantified.

---

# 12. Final Binding Dispositions

| Item | Disposition |
|---|---|
| CR026-QA historical | CONDITIONAL PASS |
| QA-PROVENANCE historical | BLOCKED |
| QA-PROVENANCE-R1 | Provenance verified |
| Session independence | OWNER ATTESTED |
| CR026-QA final | PASS — OWNER APPROVED |
| QA-01 | CLOSED |
| QA-02 | ACCEPTED LIMITATION |
| QA-03 | RATIFIED |
| QA-04 | RESOLVED |
| DEV-A01 | ACCREDITED |
| DEV-A02 | ACCREDITED |
| DEV-A03 | ACCREDITED |
| DEV-A04 | RECORDED |
| DEV-A05 | RECORDED |
| RR-01 | G6 reassessment required |
| RR-02 | G6 reassessment required |
| SEC-R1-04 | DEFERRED TO G6 |
| P6 | DEFERRED TO D5/D6 |
| FEAT-015 | IN_PROGRESS |
| FEAT-016 | DONE |
| Gates | UNCHANGED |
| SNAP-0001 | NOT CREATED |
| Commit and push | BLOCKED |
| D4-EXEC-R2 | BLOCKED |

QA-02 remains an accepted limitation, not an eliminated risk.

P6 requires separately approved assessment of missing-candle uncertainty, open positions, stop and target observation, and performance estimation before D5/D6 performance accreditation.

---

# 13. Owner Authorization — CR026-CLOSE-ADDENDUM

On 2026-11-28, the Owner issued the following authoritative resolutions A–F (verbatim, restored by CR026-CLOSE-O02-FIX, D1; they supersede the incomplete A–E transcription below):

A. Aceptar los cambios documentales ejecutados durante CR026-CLOSE, manteniendo pendiente su consolidación definitiva.

B. Reconocer DOC-C01 a DOC-C03 como omisiones de trazabilidad, no como defectos funcionales.

C. Autorizar la incorporación íntegra de las resoluciones A–H y los informes QA disponibles en esta conversación.

D. Autorizar CR026-CLOSE-ADDENDUM con Sonnet Medium, 1K tokens objetivo y cero subagentes.

E. Preservar el PASS final aprobado, las limitaciones aceptadas y los estados FEAT/gates.

F. Mantener bloqueados commit, push, descargas reales y D4-EXEC-R2 hasta verificar el addendum.

All existing operational restrictions, including the SNAP-0001 block, are preserved.

Historical transcription A–E (incomplete; superseded by A–F above, kept for traceability): the Owner explicitly confirmed:

A. Approval of the CR026-CLOSE resolutions A–H and the final CR026-QA PASS disposition, preserving the historical CONDITIONAL PASS and BLOCKED verdicts.

B. Authorization to correct this evidence package against the repository and to update `progress.md` and `session-handoff.md` with the addendum outcome.

C. Authorization to verify the four established evidence hashes and run the three existing validators.

D. Preservation of the accepted QA-02 limitation, QA-03 ratification, outstanding G6 and D5/D6 obligations, FEAT states and gate states.

E. Continued blocks on commit, push, real downloads, SNAP-0001 and D4-EXEC-R2 pending Owner review of the consolidation.

The Owner confirmed these decisions in this conversation. Session independence remains Owner-attested through `/status`, not independently inspected from session metadata. No transcript access, network, functional tests, code or contract changes, FEAT/gate changes, snapshots, preregistration, OOS/LOCKBOX use, commit or push was authorized.

# 14. Repository Comparison — 2026-11-28

The following facts were checked against the working tree for this addendum:

- `HEAD` is `f77a382`, matching the stated baseline.
- `implementation/requirements.md` and `implementation/api_contracts.md` identify contract v1.14; `api_contracts.md` specifies manifest schema 2.1.0.
- `feature_list.json` is v1.26.0; FEAT-015 is `IN_PROGRESS` and FEAT-016 is `DONE`.
- `harness/gates/gate_status.json` currently has G0–G4 `PASS` and G5–G7 `PENDING`. No gate file change is part of this addendum.
- `implementation/d4_profile_evidence.md` records the corrected transcript locator as line 265 and preserves the earlier line-264 reference with a correction note.
- The four SHA-256 values in §10 were recomputed during this addendum and match exactly.
- `scripts/validate_gates.py`, `scripts/validate_manifest.py` and `scripts/validate_requirements.py` were run after the documentary changes; each exited 0.
- The original CR026-CLOSE report recorded 29 pending paths. At addendum inspection, `git status --short` showed 30 paths: those 29 pre-existing paths plus this untracked Evidence Package. The addendum edits to `progress.md` and `session-handoff.md` do not add paths to that inventory.
- The original QA reports are represented here by the findings supplied in the conversation; this repository check did not inspect transcripts or independently reproduce their historical tests.

The addendum changes only this package, `progress.md` and `session-handoff.md`. Existing implementation/test changes remain part of the pre-existing pending worktree and are outside this addendum's change scope. No commit or push was made. D4-EXEC-R2 remains `BLOCKED`.

END OF EVIDENCE PACKAGE.