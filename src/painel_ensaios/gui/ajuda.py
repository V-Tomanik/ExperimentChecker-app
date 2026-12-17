"""Aba Ajuda: como o app funciona, versão, formatos, configurações e regras ativas."""
from __future__ import annotations

import html
import platform
import sys

from .. import __version__, config, expr, model, profiles, rules


def _e(x) -> str:
    return html.escape(str(x))


FORMATOS = [
    ("LabVIEW (leitor labview)", "Cabeçalho <code>TickTime(ms);…</code>, separador <code>;</code> e vírgula decimal. "
     "Não grava a data: o início é estimado pela data de modificação do arquivo."),
    ("LabVIEW antigo (leitor labview_antigo)", "9 colunas separadas por tabulação (iterations, resControl, "
     "valveControl, resSensor, flowSensor, T1–T4), passo de 0,1 s."),
    ("Keysight 34972A (leitor keysight)", "Cabeçalho longo (às vezes UTF-16), colunas como "
     "<code>211 &lt;T_COOL_IN&gt; (C)</code>, tempo absoluto. PT1–PT30 viram células."),
    ("Orion BMS (leitor orion)", "Corrente, SOC e tensão do pack (só as colunas que casam com algum alias). "
     "Pode ter centenas de MB; para não usar, desmarque a fonte na Importação."),
    ("Erros do Orion (leitor orion_erros)", "Códigos DTC registrados pelo BMS (viram o alerta L03)."),
    ("Fonte Cinergia (leitor cinergia)", "Tensão, corrente e potência; o horário é só a hora do dia (a data vem "
     "da fonte principal)."),
    ("MATLAB (.mat, leitor mat)", "Tabelas MATLAB (lidas com mat-io). Por padrão o .csv é preferido quando os dois "
     "existem; para o Orion o .mat é preferido (mais leve)."),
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
    fontes = "".join(f"<tr><td><b>{_e(f.nome)}</b></td><td><code>{_e(f.arquivo)}</code></td>"
                     f"<td>{_e(f.leitor or 'pelo conteúdo')}</td><td>{'sim' if f.principal else ''}</td></tr>"
                     for f in model.fontes())
    aberto = (f"<p>Ensaio aberto: <b>{_e(ensaio.name)}</b> (fontes: {_e(', '.join(ensaio.fontes))}), "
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
<li><b>Ensaios › 📂 Abrir pasta</b>: escolha a pasta, se <b>cada pasta com dados é um ensaio</b> (ex. DETEBAT,
Pump Tests) ou se cada arquivo é um ensaio (ex. HIL_v2), e o <b>perfil de verificação</b>.</li>
<li>Clique num ensaio. Na aba <b>📥 Importação</b> confira o alinhamento das fontes no gráfico, corte o início e o
fim, escreva a descrição e as observações e clique <b>💾 Gerar dataset unificado</b> (ou use <b>📥 Importar todos</b>).
</li>
<li>Na aba <b>✅ Validação</b> o ensaio é verificado (de preferência sobre o dataset unificado). Veja <b>Gráficos</b> e
<b>Alertas</b> (duplo clique num alerta leva ao trecho).</li>
<li><b>🔍 Verificar todos</b> pinta a lista (vermelho = erro, laranja = aviso, verde = ok); <b>📊 Resumo Excel</b>
junta tudo.</li>
<li>Coluna que aparece com o nome original (aviso L04): acrescente-a aos aliases de um sinal em
<b>Configuração › Sinais</b>.</li>
<li>Para mudar o que é verificado: <b>Configuração › Perfis › Duplicar…</b>, ajuste parâmetros e regras em
<b>Verificações</b>, teste com <b>▶ Testar</b> e clique <b>💾 Salvar</b>.</li>
<li>Para usar a mesma configuração em vários computadores, aponte <b>Configuração (menu) › Pasta de
configuração…</b> para uma pasta no OneDrive.</li>
</ol>

<h2>2. Como funciona</h2>
<p>São duas etapas separadas: a <b>importação</b> junta os arquivos num dataset unificado e a <b>validação</b>
verifica esse dataset.</p>
<ol>
<li><b>Leitura</b> (<code>leitura.yaml</code>): cada arquivo é ligado a uma <b>fonte de dados</b> pelo nome e lido
como uma tabela no tempo.</li>
<li><b>Sinais</b> (<code>signals.yaml</code>): cada coluna vira um <i>sinal</i> com nome fixo pelos aliases
(ex. <code>CAUDAL_VOLUM</code> → <code>flow_lpm</code>). Os aliases são uma ordem de preferência. Coluna sem alias
fica com o nome original.</li>
<li><b>Sincronização</b>: as fontes são alinhadas com a principal pela variação de um sinal comum (padrão
<code>V_mod</code>, a tensão da bateria). Na <b>importação</b> você confere, ajusta à mão, corta e grava o
<b>dataset unificado</b> na pasta do ensaio: <code>&lt;ensaio&gt;_unifiedDataset.csv</code> (lido pela validação),
<code>.mat</code> (MATLAB: <code>S = load(...); T = struct2table(S.unifiedDataset)</code>) e <code>.yaml</code>
(receita: alinhamentos, cortes, passo, descrição e observações; reimportar reaproveita). As colunas guardam os
nomes originais dos arquivos; coluna repetida em duas fontes ganha <code>_&lt;fonte&gt;</code> no fim.
Sem dataset unificado, a validação lê e sincroniza os arquivos na hora (nota L01).</li>
<li><b>Verificações</b> (perfil escolhido): as regras rodam sobre os sinais e geram alertas.
<b>Nenhuma regra está escrita no programa</b>: todas estão no arquivo do perfil.</li>
</ol>
<p>Fontes de dados configuradas (na ordem em que são testadas):</p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Fonte</th><th>Arquivo (regex)</th><th>Leitor</th>
<th>Principal</th></tr>{fontes}</table>

<h2>3. Área Ensaios</h2>
<table border=1 cellspacing=0 cellpadding=4>
<tr><td><b>📂 Abrir pasta</b></td><td>Lista os ensaios da pasta (e subpastas); os dados só são lidos quando você
clica. Aqui você escolhe como agrupar os arquivos e o perfil.</td></tr>
<tr><td><b>📥 Importar todos</b></td><td>Gera o dataset unificado de todos os ensaios da lista (só os não
importados, ou todos usando a receita salva de cada um).</td></tr>
<tr><td><b>🔍 Verificar todos</b></td><td>Lê e verifica todos (arquivos só na nuvem do OneDrive são baixados).</td></tr>
<tr><td><b>💾 Relatório HTML</b></td><td>Gráficos e alertas do ensaio aberto num HTML interativo.</td></tr>
<tr><td><b>📊 Resumo Excel</b></td><td>Uma linha por ensaio verificado e uma aba com todos os alertas.</td></tr>
<tr><td><b>Perfil de verificação</b> (no alto da aba Validação)</td><td>Perfil usado em todos os ensaios da lista.
Mudar refaz as verificações sem reler os arquivos. Perfil com erros (ex. cópia salva por outra versão) não entra na
lista e é indicado ao lado.</td></tr>
</table>
<p><b>📥 Importação</b>: descrição e observações do ensaio; tabela das fontes (usar ou não, alinhamento
automático, ajuste manual em segundos, como foi alinhada); gráfico do sinal de conferência de todas as fontes já
deslocadas, com a faixa cinza do corte (arraste as bordas); passo da reamostragem; <b>💾 Gerar dataset
unificado</b>. A coluna <b>Importado</b> da lista mostra ✓ quando o ensaio tem dataset.</p>
<p><b>✅ Validação</b>, abas: <b>Gráficos</b> (definidos em <code>graficos.yaml</code>), <b>Alertas</b>, <b>Resumo</b> (características,
fontes de dados e como cada uma foi alinhada, regras avaliadas e por que algumas não foram, colunas e sinais) e
<b>Explorar sinais</b> (inclui as colunas sem alias, com o nome original).</p>

<h2>4. Área Configuração</h2>
<p>As abas seguem o caminho dos dados. Cada uma tem uma caixa <b>Como funciona</b> no alto.</p>
<table border=1 cellspacing=0 cellpadding=4>
<tr><td><b>1. Leitura de arquivos</b></td><td><code>leitura.yaml</code>: extensões, preferência .csv/.mat, fontes de
dados (arquivo → fonte, leitor, principal) e sincronização.</td></tr>
<tr><td><b>2. Sinais</b></td><td><code>signals.yaml</code>: sinais do app e os nomes de coluna (aliases) de cada um,
em ordem de preferência.</td></tr>
<tr><td><b>3. Perfis</b></td><td>Nome e descrição do perfil; <b>parâmetros</b> (limites com nome) e
<b>variáveis</b> (expressões com nome).</td></tr>
<tr><td><b>4. Verificações</b></td><td>Lista de regras do perfil: ativar, criar (➕ Nova regra), duplicar, excluir,
editar no formulário e testar no ensaio aberto. O botão <b>YAML do perfil</b> mostra e edita o arquivo inteiro.
<b>Abrir YAML…</b> e <b>Salvar como YAML…</b> leem e gravam arquivos de perfil.</td></tr>
<tr><td><b>5. Gráficos</b></td><td><code>graficos.yaml</code>: gráficos da aba Ensaios e do relatório, e sinais do
Resumo Excel.</td></tr>
</table>
<p>O perfil <i>Padrão</i> e os arquivos .yaml vêm com o app. Salvar grava uma cópia na pasta de configuração (que
passa a valer); <b>Restaurar o do app</b> (ou excluir a cópia do perfil) volta ao original.</p>

<h2>5. Regras e expressões</h2>
<p>Cada regra tem um <b>tipo</b> (o que o programa sabe fazer) e campos (o que você decide). Passe o mouse em
qualquer campo do formulário para ver a explicação.</p>
{_rules_types_html()}
<h3>Expressões</h3>
<p>Nomes de sinais, parâmetros e variáveis do perfil, números, <code>+ − * / **</code>,
<code>&lt; &lt;= &gt; &gt;= == !=</code> e a lógica do Python: <code>and</code>, <code>or</code>, <code>not</code>
(também aceitos <code>&amp;&amp;</code>, <code>||</code>, <code>!</code> e, em perfis antigos, <code>e</code>/<code>ou</code>/<code>não</code>).
<code>True</code>/<code>False</code> = verdadeiro/falso. Exemplos:</p>
<ul>
<li><code>duty_pct &gt;= duty_min_pct and flow_lpm &gt;= vazao_min_lpm</code></li>
<li><code>not (fluido_parado and medidor_sem_leitura)</code> &nbsp;(o mesmo que <code>!(fluido_parado &amp;&amp; medidor_sem_leitura)</code>)</li>
<li><code>abs(media_movel(T_heater_out - T_return, 120)) &lt;= 1</code></li>
<li><code>media(dT_aquecedor) &gt;= aquecedor_subida_min_K</code> (numa regra de trechos: calculado em cada trecho)</li>
<li><code>abs(mediana(x - mediana_de("T_cell_*"))) &lt;= celula_outlier_K</code> (com “para cada sinal” = <code>T_cell_*</code>)</li>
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
<p>O leitor de cada fonte de dados é definido em <b>Configuração › Leitura de arquivos</b>; sem ele, o formato é
reconhecido pelo conteúdo.</p>

<h2>7. Onde ficam as configurações</h2>
<p>Pasta de configuração atual: <b><code>{_e(config.user_dir())}</code></b> (mude no menu <b>Configuração</b>).
Nela: <code>perfis/*.yaml</code> e, se você mudou, <code>leitura.yaml</code>, <code>signals.yaml</code> e
<code>graficos.yaml</code>.</p>
<p>Ordem de leitura (a última vence): arquivos do app (<code>{_e(config.PKG_CONFIG)}</code>) e depois:</p><ul>{dirs}</ul>

<h2>8. Problemas comuns</h2>
<ul>
<li><b>Windows: “Failed to load Python DLL … python312.dll”</b>: extraia o zip inteiro (com a pasta
<code>_internal</code>) antes de abrir o <code>.exe</code>; em Propriedades do zip marque <i>Desbloquear</i>.</li>
<li><b>macOS: “o app não pode ser aberto”</b>: botão direito no app → Abrir (só na primeira vez).</li>
<li><b>Abrir demora</b>: arquivos do OneDrive só na nuvem são baixados na hora; logs do Orion são grandes.</li>
<li><b>Regra “não avaliada”</b>: falta um sinal ou a condição “Só se” é falsa; veja o motivo no Resumo ou passando o
mouse em Verificações › No ensaio aberto.</li>
<li><b>Coluna com o nome original</b> (aviso L04): acrescente o nome aos aliases de um sinal em Configuração › Sinais.</li>
<li><b>Fonte “alinhada só pelo relógio”</b> (aviso L02): a fonte não tem nenhum dos sinais de sincronização em comum
com a principal; confira nos gráficos ou acrescente um sinal em <code>sincronizar.sinais</code>.</li>
</ul>
"""
