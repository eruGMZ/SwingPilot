"""Texto de los mensajes del bot (FEAT-027 AC-027-1; TC-FLOW-003; TC-AC-06 parte Telegram).

Solo da forma: no decide nada. Una evaluación o síntesis ausente se muestra como «NO DISPONIBLE»;
nunca se presenta la propuesta como consenso.
"""
from __future__ import annotations

ND = "NO DISPONIBLE"


def _items(title: str, values) -> list[str]:
    values = [str(v) for v in (values or [])]
    return [f"  {title}: " + ("; ".join(values) if values else "ninguno")]


def authorization_request(request: dict, proposal: dict, analysis: dict | None) -> str:
    analysis = analysis or {}
    ra, syn = analysis.get("risk_analysis"), analysis.get("synthesis")
    pl = request["price_limits"]
    lines = [
        "SOLICITUD DE AUTORIZACIÓN",
        f"Operación: {request['operation_id']}",
        "",
        "Propuesta",
        f"  {request['instrument']} {request['direction']}",
        f"  Entrada objetivo: {proposal.get('entry_price_target')}  Stop: {proposal.get('stop_loss_price')}",
        f"  Cantidad máxima: {request['max_quantity']}",
        f"  Entrada máx.: {pl['entry_max']}  Stop mín.: {pl['stop_loss_min']}",
        "",
        "Estrategia",
        f"  {proposal.get('strategy_id')} v{proposal.get('strategy_version')}",
        "",
        "Cálculos de riesgo",
    ]
    calcs = request.get("risk_calculations") or {}
    lines += [f"  {k}: {calcs[k]}" for k in sorted(calcs)] or [f"  {ND}"]
    lines += ["", "Evaluación del Risk Analyst (consultiva)"]
    if not ra:
        lines.append(f"  {ND}")
    else:
        lines += _items("Riesgos ocultos", ra.get("hidden_risks"))
        lines += _items("Incoherencias entrada/stop/objetivo", ra.get("entry_stop_target_inconsistencies"))
        lines += _items("Exposición a eventos", ra.get("external_event_exposure"))
        lines += _items("Riesgos de datos/operación", ra.get("operational_data_risks"))
        lines += _items("Supuestos cuestionados", ra.get("challenged_assumptions"))
    lines += ["", "Desacuerdos e incertidumbre (no es consenso)"]
    if not syn:
        lines.append(f"  {ND}")
    else:
        tp = syn.get("trade_proposal") or {}
        lines.append(f"  Decisión de la síntesis: {syn.get('decision', ND)}")
        lines += _items("Señales en conflicto", tp.get("conflicting_signals"))
        lines.append(f"  Notas de incertidumbre: {tp.get('uncertainty_notes') or 'ninguna'}")
        lines += _items("Datos faltantes", syn.get("missing_data"))
        for agent, s in sorted((syn.get("agent_summaries") or {}).items()):
            lines.append(f"  {agent}: {s.get('key_finding')} (confianza {s.get('confidence')})")
    lines += ["", f"Vigencia hasta (UTC): {request['valid_until_utc']}",
              f"Revocar: /revoke {request['operation_id']}"]
    notes = request.get("notifications") or []
    if notes:
        lines += ["", "Avisos pendientes"] + [f"  {notification(n)}" for n in notes]
    return "\n".join(lines)


def notification(n: dict) -> str:
    t = n.get("type")
    if t == "MONTHLY_TRADE_LIMIT_RELEASED":
        return f"Límite mensual de operaciones liberado por cambio de mes ({n.get('month')})."
    if t == "AUTHORIZATION_SEND_FAILED":
        return f"Falló el envío de la solicitud de la operación {n.get('operation_id')}; quedó INVALIDATED."
    return f"Aviso del Risk Manager: {t}"


def budget_warning(month: str, spent: float, threshold: float, cap: float) -> str:
    return (f"AI_BUDGET_WARNING: gasto de IA de {month} = ${spent:.2f} "
            f"(aviso en ${threshold:.2f}; tope ${cap:.2f}).")
