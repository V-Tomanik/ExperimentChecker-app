"""Aba Ajuda: como o app funciona, versão, formatos, configurações e regras ativas."""
from __future__ import annotations

import html
import platform
import sys

from .. import __version__, config, expr, mapping, profiles, rules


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


def _rules_types_html() -> str:
    out = []
    for tipo, spec in rules.TIPOS.items():
        rows = "".join(f"<tr><td><b>{_e(lab)}</b>{' *' if req else ''}<br><code>{_e(key)}</code></td>"
                       f"<td>{_e(long_)}</td></tr>" for key, lab, kind, req, short, long_ in spec["campos"])
        out.append(f"<h4>{_e(spec['titulo'])} <code>tipo: {tipo}</code></h4><p>{_e(spec['descricao'])}</p>"
                   f"<table border=1 cellspacing=0 cellpadding=4>{rows}</table>")
    comuns = "".join(f"<tr><td><b>{_e(lab)}</b>{' *' if req else ''}<br><code>{_e(key)}</code></td><td>{_e(long_)}</td></tr>"
                     for key, lab, kind, req, short, long_ in rules.COMUNS)
    return (f"<h3>Campos de todas as regras</h3><table border=1 cellspacing=0 cellpadding=4>{comuns}</table>"
            "<p>* = obrigatório.</p><h3>Tipos de regra</h3>" + "".join(out))


def help_html(perfil: profiles.Profile | None = None, ensaio=None) -> str:
    perfil = perfil or profiles.default()
    frozen = getattr(sys, "frozen", False)
    dirs = "".join(f"<li><code>{_e(d)}</code>{' (existe)' if d.is_dir() else ''}</li>" for d in config.search_dirs())
    fmt = "".join(f"<tr><td><b>{_e(a)}</b></td><td>{b}</td></tr>" for a, b in FORMATOS)
    regras = "".join(
        f"<tr style='color:{'#000' if r.get('ativa', True) is not False else '#999'}'><td>{_e(r.get('id'))}</td>"
        f"<td>{_e(rules.TIPOS.get(r.get('tipo'), {}).get('titulo', r.get('tipo')))}</td><td>{_e(r.get('nome'))}</td>"
        f"<td>{_e(r.get('nivel', 'aviso'))}</td><td>{'sim' if r.get('ativa', True) is not False else 'não'}</td></tr>"
        for r in perfil.regras if isinstance(r, dict))
    params = "".join(f"<tr><td><code>{_e(k)}</code></td><td>{_e(v)}</td></tr>" for k, v in perfil.parametros.items())
    funcs = "".join(f"<tr><td><code>{_e(sig)}</code></td><td>{_e(d)}</td></tr>" for sig, d in expr.FUNCOES.values())
    vars_ = "".join(f"<tr><td><code>{_e(k)}</code></td><td>{_e(v)}</td></tr>" for k, v in expr.VARIAVEIS_EXTRA.items())
    thermal = perfil.thermal()
    fl = thermal.get("fluid", {})
    aberto = (f"<p>Ensaio aberto: <b>{_e(ensaio.name)}</b> (tipo <code>{_e(ensaio.family)}</code>), "
              f"{len(ensaio.df.columns) - 1} sinais.</p>") if ensaio is not None else ""
    return f"""
<h1>Painel de ensaios térmicos <small>v{_e(__version__)}</small></h1>
<p>Python {_e(platform.python_version())} · {_e(platform.system())} {_e(platform.machine())} ·
{'executável' if frozen else 'rodando pelo Python'} · pasta de configuração: <code>{_e(config.user_dir())}</code></p>
{aberto}
<p><b>Índice:</b> 1. Guia rápido · 2. Como funciona · 3. Área Ensaios · 4. Área Configuração · 5. Regras e
expressões · 6. Arquivos lidos · 7. Onde ficam as configurações · 8. Problemas comuns</p>

<h2>1. Guia rápido</h2>
<ol>
<li><b>Ensaios › 📂 Abrir pasta</b>: escolha a pasta com os ensaios (ou a pasta-mãe de todos).</li>
<li>Clique num ensaio: ele é lido e verificado. Veja <b>Gráficos</b> e <b>Alertas</b> (duplo clique num alerta leva ao
trecho).</li>
<li><b>🔍 Verificar todos</b> pinta a lista (vermelho = erro, laranja = aviso, verde = ok); <b>📊 Resumo Excel</b>
junta tudo.</li>
<li>Para mudar o que é verificado: <b>Configuração › Perfis › Duplicar…</b>, ajuste parâmetros e regras em
<b>Verificações</b>, teste com <b>▶ Testar</b> e clique <b>💾 Salvar</b>.</li>
<li>Coluna não reconhecida ou com escala errada: <b>Configuração › Mapeamento de colunas</b>.</li>
<li>Para usar a mesma configuração em vários computadores, aponte <b>Configuração (menu) › Pasta de
configuração…</b> para uma pasta no OneDrive.</li>
</ol>

<h2>2. Como funciona</h2>
<ol>
<li><b>Leitura</b> (<code>leitura.yaml</code>): o app acha os ensaios pela pasta, decide o papel de cada arquivo pelo
nome e lê cada um pelo formato. Arquivos auxiliares (Orion, fonte) são alinhados no tempo.</li>
<li><b>Mapeamento</b> (<code>signals.yaml</code> + <code>mapeamento.yaml</code>): cada coluna vira um <i>sinal</i>
com nome fixo (ex. <code>CAUDAL_VOLUM</code> → <code>flow_lpm</code>).</li>
<li><b>Calor</b> (<code>thermal.yaml</code>): para cada elemento, <b>Q = ṁ·c<sub>p</sub>·(T<sub>saída</sub> −
T<sub>entrada</sub>)</b> com as propriedades do {_e(fl.get('name', 'fluido'))}.</li>
<li><b>Verificações</b> (perfil): as regras do perfil escolhido rodam sobre os sinais e geram alertas.
<b>Nenhuma regra está escrita no programa</b>: todas estão no arquivo do perfil.</li>
</ol>

<h2>3. Área Ensaios</h2>
<table border=1 cellspacing=0 cellpadding=4>
<tr><td><b>📂 Abrir pasta</b></td><td>Lista os ensaios da pasta; os dados só são lidos quando você clica.</td></tr>
<tr><td><b>🔍 Verificar todos</b></td><td>Lê e verifica todos (arquivos só na nuvem do OneDrive são baixados).</td></tr>
<tr><td><b>💾 Relatório HTML</b></td><td>Gráficos e alertas do ensaio aberto num HTML interativo.</td></tr>
<tr><td><b>📊 Resumo Excel</b></td><td>Uma linha por ensaio verificado e uma aba com todos os alertas.</td></tr>
<tr><td><b>Ler Orion</b></td><td>Lê os logs do BMS (corrente, SOC). Desligue para abrir mais rápido.</td></tr>
<tr><td><b>Média móvel do calor (s)</b></td><td>Janela da média móvel aplicada às potências Q antes de gráficos,
energias e regras (padrão 30 s). Uma janela maior limpa o ruído, mas atrasa degraus. 0 = sem média.</td></tr>
<tr><td><b>Perfil</b></td><td><i>Automático</i>: cada ensaio usa o perfil de maior prioridade que serve para ele
(nome e tipo). Ou force um perfil para todos.</td></tr>
</table>
<p>Abas: <b>Gráficos</b> (definidos em <code>graficos.yaml</code>), <b>Alertas</b>, <b>Resumo</b> (características,
energias, regras avaliadas e por que algumas não foram, arquivos, mapeamento) e <b>Explorar sinais</b>.</p>

<h2>4. Área Configuração</h2>
<table border=1 cellspacing=0 cellpadding=4>
<tr><td><b>Perfis</b></td><td>O que é o perfil e quando vale (nomes de ensaio, tipos, prioridade);
<b>parâmetros</b> (limites com nome) e <b>variáveis</b> (expressões com nome).</td></tr>
<tr><td><b>Verificações</b></td><td>Lista de regras do perfil: ativar, criar (➕ Nova regra), duplicar, excluir,
editar no formulário e testar no ensaio aberto. O botão <b>YAML do perfil</b> mostra e edita o arquivo inteiro.
<b>Abrir YAML…</b> e <b>Salvar como YAML…</b> leem e gravam arquivos de perfil.</td></tr>
<tr><td><b>Mapeamento de colunas</b></td><td>Coluna original → sinal, ignorar, escala/offset, escopo por nome de
ensaio, sinais novos (<code>mapeamento.yaml</code>).</td></tr>
<tr><td><b>Leitura de arquivos</b></td><td><code>leitura.yaml</code>: o que é um ensaio, papel dos arquivos, leitura
do nome, tipos de ensaio, sincronização.</td></tr>
<tr><td><b>Gráficos</b></td><td><code>graficos.yaml</code>: gráficos da aba Ensaios e do relatório.</td></tr>
<tr><td><b>Calor e fluido</b></td><td><code>thermal.yaml</code>: fluido, aquecedor, elementos e balanços.</td></tr>
<tr><td><b>Sinais</b></td><td><code>signals.yaml</code>: sinais do app e os nomes de coluna de cada um.</td></tr>
</table>
<p>O perfil <i>Padrão</i> vem com o app. Salvar grava uma cópia com o mesmo nome na pasta de configuração (que passa a
valer); excluir a cópia volta ao original. Os outros arquivos funcionam igual: <b>Restaurar o do app</b> apaga a sua
versão.</p>

<h2>5. Regras e expressões</h2>
<p>Cada regra tem um <b>tipo</b> (o que o programa sabe fazer) e campos (o que você decide). Passe o mouse em
qualquer campo do formulário para ver a explicação.</p>
{_rules_types_html()}
<h3>Expressões</h3>
<p>Nomes de sinais, parâmetros e variáveis do perfil, números, <code>+ − * / **</code>,
<code>&lt; &lt;= &gt; &gt;= == !=</code>, <code>e</code>, <code>ou</code>, <code>não</code>. Exemplos:</p>
<ul>
<li><code>duty_pct &gt;= duty_min_pct e flow_lpm &gt;= vazao_min_lpm</code></li>
<li><code>abs(media_movel(T_heater_out - T_return, 120)) &lt;= 1</code></li>
<li><code>media(Q_heater) / media(P_aquecedor_esperada)</code> (numa regra de trechos: calculado em cada trecho)</li>
<li><code>abs(mediana(x - mediana_celulas())) &lt;= celula_outlier_K</code> (com “para cada sinal” = <code>T_cell_*</code>)</li>
</ul>
<p>Em títulos e explicações, <code>{{expressão:.1f}}</code> mostra um valor calculado no trecho do alerta, e
<code>{{rotulo}}</code> / <code>{{sinal}}</code> o sinal atual.</p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Função</th><th>O que faz</th></tr>{funcs}</table><p></p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Nome</th><th>O que é</th></tr>{vars_}</table>
<p>Uma regra que usa um sinal que o ensaio não tem fica <i>não avaliada</i> (o motivo aparece no Resumo).</p>

<h3>Perfil “{_e(perfil.nome)}”</h3>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Parâmetro</th><th>Valor</th></tr>{params}</table><p></p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Código</th><th>Tipo</th><th>Título</th><th>Nível</th>
<th>Ativa</th></tr>{regras}</table>

<h2>6. Arquivos que o app lê</h2>
<table border=1 cellspacing=0 cellpadding=4>{fmt}</table>
<p>O formato é reconhecido pelo conteúdo. O papel (principal, Orion, fonte…), os tokens do nome do ensaio (TA, CF…)
e os tipos de ensaio ficam em <b>Configuração › Leitura de arquivos</b>.</p>

<h2>7. Onde ficam as configurações</h2>
<p>Pasta de configuração atual: <b><code>{_e(config.user_dir())}</code></b> (mude no menu <b>Configuração</b>).
Nela: <code>perfis/*.yaml</code>, <code>mapeamento.yaml</code> e, se você mudou, <code>leitura.yaml</code>,
<code>graficos.yaml</code>, <code>thermal.yaml</code>, <code>signals.yaml</code>. Regras de mapeamento salvas:
{len(mapping.load().colunas)}.</p>
<p>Ordem de leitura (a última vence): arquivos do app (<code>{_e(config.PKG_CONFIG)}</code>) e depois:</p><ul>{dirs}</ul>

<h2>8. Problemas comuns</h2>
<ul>
<li><b>Windows: “Failed to load Python DLL … python312.dll”</b>: extraia o zip inteiro (com a pasta
<code>_internal</code>) antes de abrir o <code>.exe</code>; em Propriedades do zip marque <i>Desbloquear</i>.</li>
<li><b>macOS: “o app não pode ser aberto”</b>: botão direito no app → Abrir (só na primeira vez).</li>
<li><b>Abrir demora</b>: arquivos do OneDrive só na nuvem são baixados na hora; logs do Orion são grandes.</li>
<li><b>Regra “não avaliada”</b>: falta um sinal ou a condição “Só se” é falsa; veja o motivo no Resumo ou passando o
mouse em Verificações › No ensaio aberto.</li>
<li><b>Coluna não reconhecida</b>: Configuração › Mapeamento de colunas › “só não reconhecidas”.</li>
</ul>
"""
