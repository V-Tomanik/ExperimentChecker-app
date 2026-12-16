"""Aba Ajuda: como o app funciona, versão, formatos, configurações e regras ativas."""
from __future__ import annotations

import html
import platform
import sys

from .. import __version__, checks, config, expr, mapping, profiles, userrules


def _e(x) -> str:
    return html.escape(str(x))


FORMATOS = [
    ("LabVIEW (.csv)", "Cabeçalho <code>TickTime(ms);…</code>, separador <code>;</code> e vírgula decimal. "
     "Não grava a data: o início é estimado pela data de modificação do arquivo."),
    ("LabVIEW antigo (.csv/.txt sem cabeçalho)", "9 colunas separadas por tabulação (iterations, resControl, "
     "valveControl, resSensor, flowSensor, T1–T4), passo de 0,1 s."),
    ("Keysight 34972A (*_logger.csv)", "Cabeçalho longo (às vezes UTF-16), colunas como "
     "<code>211 &lt;T_COOL_IN&gt; (C)</code>, tempo absoluto. PT1–PT30 viram células."),
    ("Orion BMS (*_orion.csv, orionbms_log_*.csv)", "Corrente, SOC e tensão do pack. Pode ter centenas de MB: "
     "desligue <b>Ler Orion</b> para ir mais rápido."),
    ("Erros do Orion (*error*.csv)", "Códigos DTC registrados pelo BMS."),
    ("Fonte Cinergia (*_source.csv)", "Tensão, corrente e potência; o horário é só a hora do dia."),
    ("MATLAB (.mat)", "Tabelas MATLAB (lidas com mat-io). Usadas quando não há CSV equivalente; "
     "para o Orion o .mat é preferido (mais leve)."),
    ("HIL_v2 (.csv)", "LabVIEW com nomes em espanhol (TEntradaTanque, TSalidaColdP, FlowInTank, DutyCycle…)."),
]


def help_html(perfil: profiles.Profile | None = None, ensaio=None) -> str:
    perfil = perfil or profiles.default()
    frozen = getattr(sys, "frozen", False)
    dirs = "".join(f"<li><code>{_e(d)}</code>{' (existe)' if d.is_dir() else ''}</li>" for d in config.search_dirs())

    fmt = "".join(f"<tr><td><b>{_e(a)}</b></td><td>{b}</td></tr>" for a, b in FORMATOS)

    rows = []
    for code, nome, desc, lims in checks.builtin_rules():
        st = perfil.builtin_setting(code)
        ativa = st.get("ativa", True) is not False
        rows.append(f"<tr style='color:{'#000' if ativa else '#999'}'><td>{code}</td><td>{_e(nome)}</td>"
                    f"<td>{_e(desc)}</td><td>{'sim' if ativa else 'não'}</td>"
                    f"<td>{_e(st.get('nivel') or 'do programa')}</td></tr>")
    for r in perfil.regras:
        ativa = r.get("ativa", True) is not False
        tipo = userrules.TIPOS.get(r.get("tipo"), {}).get("titulo", r.get("tipo"))
        rows.append(f"<tr style='color:{'#060' if ativa else '#999'}'><td>{_e(r.get('id'))}</td>"
                    f"<td>{_e(r.get('nome'))}</td><td>Criada no app: {_e(tipo)}</td>"
                    f"<td>{'sim' if ativa else 'não'}</td><td>{_e(r.get('nivel', 'aviso'))}</td></tr>")
    regras = "".join(rows)

    funcs = "".join(f"<tr><td><code>{_e(sig)}</code></td><td>{_e(d)}</td></tr>" for sig, d in expr.FUNCOES.values())
    vars_ = "".join(f"<tr><td><code>{_e(k)}</code></td><td>{_e(v)}</td></tr>" for k, v in expr.VARIAVEIS_EXTRA.items())
    tipos = "".join(f"<li><b>{_e(s['titulo'])}</b>: {_e(s['descricao'])}</li>" for s in userrules.TIPOS.values())

    thermal = perfil.thermal()
    fl = thermal.get("fluid", {})
    elems = "".join(
        f"<tr><td>{_e(s.get('label', k))}</td><td><code>{_e(s['T_in'])}</code> → <code>{_e(s['T_out'])}</code></td>"
        f"<td><code>{_e(s['flow'])}</code></td><td>{_e(', '.join(s.get('familias') or ['todos']))}</td></tr>"
        for k, s in (thermal.get("elements") or {}).items())
    nmap = len(mapping.load().colunas)

    aberto = ""
    if ensaio is not None:
        aberto = (f"<p>Ensaio aberto: <b>{_e(ensaio.name)}</b> (tipo <code>{_e(ensaio.family)}</code>), "
                  f"{len(ensaio.df.columns) - 1} sinais.</p>")

    return f"""
<h1>Painel de ensaios térmicos <small>v{_e(__version__)}</small></h1>
<p>Python {_e(platform.python_version())} · {_e(platform.system())} {_e(platform.machine())} ·
{'executável' if frozen else 'rodando pelo Python'}</p>
{aberto}

<h2>Como funciona</h2>
<ol>
<li><b>Leitura</b>: o app procura os ensaios na pasta aberta (pastas <code>aNNN</code>/<code>pNNN</code> ou cada arquivo
principal, como no HIL) e lê cada arquivo pelo formato (tabela abaixo). Arquivos auxiliares (Orion, fonte, logger)
são alinhados no tempo pelo relógio e, quando o relógio é aproximado, pela correlação da tensão.</li>
<li><b>Mapeamento</b>: cada coluna vira um <i>sinal canônico</i> com nome fixo (ex. <code>CAUDAL_VOLUM</code>,
<code>FlowRead</code> → <code>flow_lpm</code>). Os nomes conhecidos ficam em <code>signals.yaml</code>; as suas
mudanças (aba <b>Mapeamento</b>) têm prioridade e podem corrigir escala e offset.</li>
<li><b>Calor</b>: para cada elemento (aquecedor, cold plate, tanque…) o app calcula
<b>Q = ṁ · c<sub>p</sub> · (T<sub>saída</sub> − T<sub>entrada</sub>)</b>, o calor ganho pelo fluido, com as
propriedades do {_e(fl.get('name', 'fluido'))} em função da temperatura.</li>
<li><b>Verificações</b>: as regras do <b>perfil</b> rodam sobre os sinais e geram alertas
(<span style='color:#b00'>erro</span>, <span style='color:#c60'>aviso</span>, info) com o trecho de tempo.
Duplo clique num alerta leva ao trecho nos gráficos.</li>
</ol>

<h2>Barra de ferramentas</h2>
<table border=1 cellspacing=0 cellpadding=4>
<tr><td><b>📂 Abrir pasta</b></td><td>Escolhe a pasta com os ensaios (ex. <i>Pump Tests</i>, <i>DETEBAT Tests</i>, HIL).
Só os nomes são lidos nessa hora; os dados são lidos quando você clica no ensaio.</td></tr>
<tr><td><b>🔍 Verificar todos</b></td><td>Lê e verifica todos os ensaios da lista (pode demorar com arquivos do
OneDrive que ainda não foram baixados).</td></tr>
<tr><td><b>💾 Relatório HTML</b></td><td>Salva os gráficos e alertas do ensaio aberto num arquivo HTML interativo.</td></tr>
<tr><td><b>📊 Resumo Excel</b></td><td>Uma linha por ensaio verificado e uma aba com todos os alertas.</td></tr>
<tr><td><b>Ler Orion</b></td><td>Lê os logs do BMS (corrente, SOC, tensão do pack). Desligue para abrir mais rápido
ensaios com logs grandes.</td></tr>
<tr><td><b>Média móvel do calor (s)</b></td><td>Janela da média móvel aplicada às potências Q antes de gráficos,
energias e regras (padrão 30 s). Os sensores têm ruído e ΔT pequenos; uma janela maior deixa a curva mais
limpa, mas atrasa degraus. 0 = sem média.</td></tr>
<tr><td><b>Perfil</b></td><td><i>Automático</i> escolhe, para cada ensaio, o perfil de maior prioridade cujo
padrão de nome e tipo servem; ou force um perfil para todos.</td></tr>
</table>

<h2>Arquivos que o app lê</h2>
<table border=1 cellspacing=0 cellpadding=4>{fmt}</table>
<p>Nomes de pasta como <code>a020_C0.3_D0.3_TA30_TF_CF</code> são interpretados: C/D = C-rate de carga/descarga,
TA = T ambiente, TF = T do fluido, CF = vazão, CT = T do chiller, B0/B1 = sem/com bateria. Esses valores podem ser
usados nas regras (TA, CF…).</p>

<h2>Perfis e regras</h2>
<p>Um <b>perfil</b> (arquivo .yaml) diz quais regras rodam, com que limites e nível, e para quais ensaios vale.
Na aba <b>Verificações</b> você pode ligar/desligar regras, mudar limites e o nível, criar regras novas e
testá-las no ensaio aberto antes de salvar. Perfis podem ser exportados e importados para compartilhar com outras
pessoas. O perfil <i>Padrão</i> vem com o app; para mudá-lo, use <b>Duplicar</b>.</p>
<p>Tipos de regra que você pode criar sem programar:</p><ul>{tipos}</ul>

<h3>Expressões</h3>
<p>Use os nomes dos sinais (lista na aba Verificações), números e
<code>+ − * / **</code>, <code>&lt; &lt;= &gt; &gt;= == !=</code>, <code>e</code>, <code>ou</code>, <code>não</code>
(ou <code>and</code>/<code>or</code>/<code>not</code>). Exemplos:</p>
<ul>
<li><code>duty_pct &gt; 10 e flow_lpm &gt; 0.3</code></li>
<li><code>abs(T_cp_out - T_cp_in) &lt; 0.3</code></li>
<li><code>derivada(T_heater_out, 60) &gt; 0.01</code> (subindo mais de 0,01 K/s, com média de 60 s)</li>
<li><code>T_cell_max - T_cp_in</code></li>
<li><code>Q_heater / maximo(P_aquecedor_esperada, 1)</code></li>
</ul>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Função</th><th>O que faz</th></tr>{funcs}</table>
<p></p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Variável extra</th><th>O que é</th></tr>{vars_}</table>
<p>Se uma regra usa um sinal que o ensaio não tem, ela aparece como <i>não avaliada</i> (não gera alerta).</p>

<h3>Regras no perfil “{_e(perfil.nome)}”</h3>
<table border=1 cellspacing=0 cellpadding=4>
<tr><th>Código</th><th>Nome</th><th>O que verifica</th><th>Ativa</th><th>Nível</th></tr>{regras}</table>

<h2>Mapeamento de colunas</h2>
<p>Na aba <b>Mapeamento</b> aparecem todas as colunas dos arquivos do ensaio aberto e o sinal em que cada uma virou.
Você pode mandar uma coluna para outro sinal, ignorá-la, corrigir <b>escala</b> e <b>offset</b>
(valor = bruto × escala + offset) e criar sinais novos. O <b>escopo</b> limita a mudança a alguns ensaios
(<code>*</code> = todos, <code>a01*</code>, <code>p03*</code> ou o nome exato). Tudo fica num arquivo
<code>mapeamento.yaml</code> que pode ser exportado e importado. Regras salvas agora: {nmap}.</p>

<h2>Trocas de calor</h2>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Elemento</th><th>Sensores (entrada → saída)</th>
<th>Vazão</th><th>Tipos de ensaio</th></tr>{elems}</table>
<p>Potência nominal do aquecedor: {_e((thermal.get('heater') or {}).get('nominal_W', '?'))} W.
Os elementos e o fluido ficam em <code>thermal.yaml</code> (ou na seção <code>calor</code> de um perfil).</p>

<h2>Onde ficam as configurações</h2>
<p>Pasta de configuração atual (onde o app grava perfis e mapeamento):
<b><code>{_e(config.user_dir())}</code></b>. Mude em <b>Configuração → Pasta de configuração…</b>; uma pasta no
OneDrive deixa os mesmos perfis nos dois computadores.</p>
<p>Ordem de leitura (a última vence): arquivos do app (<code>{_e(config.PKG_CONFIG)}</code>) e depois:</p>
<ul>{dirs}</ul>
<p>Em cada pasta: <code>perfis/*.yaml</code>, <code>mapeamento.yaml</code> e, se quiser, <code>signals.yaml</code>,
<code>thermal.yaml</code>, <code>rules.yaml</code> com só as chaves que mudam.</p>

<h2>Problemas comuns</h2>
<ul>
<li><b>Windows: “Failed to load Python DLL … python312.dll”</b>: extraia o zip inteiro (inclusive a pasta
<code>_internal</code>) antes de abrir o <code>.exe</code>; se o zip veio de dentro de outro zip, extraia os dois.
Antivírus/Smart App Control podem bloquear: em Propriedades do zip marque <i>Desbloquear</i> antes de extrair.</li>
<li><b>macOS: “o app não pode ser aberto”</b>: clique com o botão direito no app → Abrir (só na primeira vez).</li>
<li><b>Abrir demora</b>: arquivos do OneDrive “só na nuvem” são baixados na hora; logs do Orion são grandes
(desligue <b>Ler Orion</b>).</li>
<li><b>Sinais do Orion/fonte deslocados</b>: veja os avisos L01–L03 no ensaio; o alinhamento pela data do arquivo
é aproximado.</li>
<li><b>Uma coluna não foi reconhecida</b>: aba Mapeamento → filtro “só não reconhecidas”.</li>
</ul>
"""
