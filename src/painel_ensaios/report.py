"""Relatório HTML autocontido de um ensaio (abre em qualquer navegador)."""
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

import numpy as np

from . import __version__, checks, panels, schema
from .checks import Report

CORES_NIVEL = {"erro": "rgba(214,39,40,0.18)", "aviso": "rgba(255,160,0,0.16)", "info": "rgba(31,119,180,0.08)"}
PALETA = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf",
          "#7f7f7f", "#bcbd22", "#393b79", "#637939"]


def shaded_alerts(rep: Report, max_frac: float = 0.25):
    """Alertas com trecho localizado (os que cobrem quase o ensaio todo não são sombreados)."""
    dur = max(rep.ensaio.duration_s, 1.0)
    out = []
    for a in rep.alerts:
        if a.t_ini is None or a.nivel == "info":
            continue
        span = (a.t_fim or a.t_ini) - a.t_ini
        if span <= max_frac * dur:
            out.append(a)
    return out


def figure(rep: Report, smooth_s: float = 30.0, max_points: int = 4000):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    pans = panels.build(rep, smooth_s)
    t = panels.time_axis(rep)
    specs = [[{"secondary_y": True}] for _ in pans]
    fig = make_subplots(rows=len(pans), cols=1, shared_xaxes=True, vertical_spacing=0.04,
                        subplot_titles=[p.title for p in pans], specs=specs)
    for r, p in enumerate(pans, start=1):
        if p.band:
            tt, lo = panels.decimate(t, p.band[1], max_points)
            _, hi = panels.decimate(t, p.band[2], max_points)
            fig.add_trace(go.Scatter(x=tt, y=hi, line=dict(width=0), showlegend=False, hoverinfo="skip",
                                     legendgroup=f"g{r}"), row=r, col=1)
            fig.add_trace(go.Scatter(x=tt, y=lo, fill="tonexty", line=dict(width=0), name=p.band[0],
                                     fillcolor="rgba(150,150,150,0.3)", legendgroup=f"g{r}", legend=f"legend{r}"),
                          row=r, col=1)
        for i, tr in enumerate(p.traces):
            tt, yy = panels.decimate(t, tr.y, max_points)
            fig.add_trace(go.Scattergl(x=tt, y=yy, name=f"{tr.name} [{tr.unit}]", mode="lines",
                                       line=dict(color=PALETA[i % len(PALETA)], width=1.3,
                                                 dash="dash" if tr.dash else "solid"),
                                       legend=f"legend{r}"),
                          row=r, col=1, secondary_y=(tr.axis == "y2"))
        fig.update_yaxes(title_text=p.ylabel, row=r, col=1, secondary_y=False)
        if p.y2label and any(tr.axis == "y2" for tr in p.traces):
            fig.update_yaxes(title_text=p.y2label, row=r, col=1, secondary_y=True, showgrid=False)
    # trechos com alerta
    dur = max(rep.ensaio.duration_s, 1.0)
    for a in shaded_alerts(rep):
        t1 = a.t_fim if a.t_fim is not None and a.t_fim > a.t_ini else a.t_ini + 10
        fig.add_vrect(x0=a.t_ini / 60, x1=t1 / 60, fillcolor=CORES_NIVEL[a.nivel], line_width=0, layer="below")
    h = 330 * len(pans)
    fig.update_layout(height=h, hovermode="x unified", margin=dict(l=60, r=20, t=40, b=40),
                      template="plotly_white")
    # uma legenda ao lado de cada gráfico
    for r in range(1, len(pans) + 1):
        dom = fig.layout[f"yaxis{2 * r - 1 if r > 1 else ''}"].domain
        fig.update_layout({f"legend{r}": dict(y=dom[1], yanchor="top", x=1.02, xanchor="left",
                                              font=dict(size=10))})
    fig.update_xaxes(title_text="Tempo (min)", row=len(pans), col=1)
    return fig


def _table(rows: list[dict], cls: str = "") -> str:
    if not rows:
        return "<p><i>nada</i></p>"
    cols = list(rows[0].keys())
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols)
    body = ""
    for r in rows:
        tr_cls = f' class="{r.get("nivel", "")}"' if "nivel" in r else ""
        body += f"<tr{tr_cls}>" + "".join(f"<td>{html.escape('' if r[c] is None else str(r[c]))}</td>" for c in cols) + "</tr>"
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


CSS = """
body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;color:#222}
h1{margin-bottom:4px} .sub{color:#666;margin-top:0}
table{border-collapse:collapse;font-size:13px;margin:8px 0 20px}
td,th{border:1px solid #ddd;padding:4px 8px;text-align:left;vertical-align:top}
th{background:#f4f4f4} tr.erro td{background:#fde2e2} tr.aviso td{background:#fff1d6}
tr.info td{background:#eef5fb} .kpi{display:inline-block;margin-right:28px}
.kpi b{font-size:22px;display:block} details{margin:10px 0}
"""


def html_report(rep: Report, smooth_s: float = 30.0) -> str:
    e = rep.ensaio
    s = checks.summary(rep)
    fig = figure(rep, smooth_s)
    kpis = (f'<div class="kpi"><b>{s["duracao_min"]:.0f} min</b>duração</div>'
            f'<div class="kpi"><b>{s["passo_s"]:.2f} s</b>passo</div>'
            f'<div class="kpi"><b style="color:#c00">{s["erros"]}</b>erros</div>'
            f'<div class="kpi"><b style="color:#d80">{s["avisos"]}</b>avisos</div>')
    energias = [{"elemento": el.label + (" (a confirmar)" if el.confirmar else ""),
                 "entrada": schema.signal_info(el.T_in).label, "saída": schema.signal_info(el.T_out).label,
                 "vazão": schema.signal_info(el.flow).label,
                 "energia ganha pelo fluido [kJ]": round(el.energy_kJ(e.df["t_s"]), 1),
                 "Q médio [W]": round(float(np.nanmean(el.Q)), 1)} for el in rep.elements.values()]
    alerts = [a.as_dict() for a in rep.alerts]
    mapping = [{"sinal": schema.signal_info(k).label, "nome canônico": k, "coluna/origem": v,
                "a confirmar": "sim" if schema.signal_info(k).confirmar else ""}
               for k, v in sorted(e.mapping.items())]
    runs = [{"regra": r.nome, "avaliada": "sim" if r.avaliada else "não (faltam sinais)",
             "alertas": len(r.alertas)} for r in rep.runs]
    meta = [{"campo": k, "valor": v} for k, v in e.meta.items()]
    files = [{"papel": k, "arquivo": str(v)} for k, v in e.sources.items()]
    plot = fig.to_html(full_html=False, include_plotlyjs=True, config={"displaylogo": False})
    return f"""<!DOCTYPE html><html lang="pt"><head><meta charset="utf-8">
<title>{html.escape(e.name)} — painel de ensaios</title><style>{CSS}</style></head><body>
<h1>{html.escape(e.name)}</h1>
<p class="sub">Tipo: {e.family} · Início: {s['inicio'] or 'desconhecido'} · Gerado em {datetime.now():%Y-%m-%d %H:%M} ·  painel v{__version__} · perfil {html.escape(rep.perfil)}</p>
{kpis}
<h2>Alertas</h2>{_table(alerts)}
<h2>Gráficos</h2><p class="sub">Faixas vermelhas/laranja marcam trechos com erro/aviso. Sinais com "(?)" têm mapeamento a confirmar.</p>
{plot}
<h2>Trocas de calor</h2>{_table(energias)}
<details><summary>Regras executadas</summary>{_table(runs)}</details>
<details><summary>Mapeamento de colunas</summary>{_table(mapping)}
<p>Colunas não reconhecidas: {html.escape(', '.join(map(str, e.unmapped)) or 'nenhuma')}</p></details>
<details><summary>Arquivos e nome do ensaio</summary>{_table(files)}{_table(meta)}</details>
</body></html>"""


def save_html(rep: Report, path: Path, smooth_s: float = 30.0) -> Path:
    path = Path(path)
    path.write_text(html_report(rep, smooth_s), encoding="utf-8")
    return path
