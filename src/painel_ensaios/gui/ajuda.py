"""Aba Ajuda: como o app funciona, versão, formatos, configurações e regras ativas."""
from __future__ import annotations

import html
import platform
import sys

from .. import __version__, config, expr, model, profiles, rules


def _e(x) -> str:
    return html.escape(str(x))


FORMATOS = [
    ("LabVIEW (reader labview)", "Header <code>TickTime(ms);…</code>, <code>;</code> separator and decimal comma. "
     "Does not store the date: the start is estimated from the file's modification time."),
    ("Old LabVIEW (reader labview_antigo)", "9 tab-separated columns (iterations, resControl, "
     "valveControl, resSensor, flowSensor, T1–T4), 0.1 s step."),
    ("Keysight 34972A (reader keysight)", "Long header (sometimes UTF-16), columns such as "
     "<code>211 &lt;T_COOL_IN&gt; (C)</code>, absolute time. PT1–PT30 become cells."),
    ("Orion BMS (reader orion)", "Pack current, SOC and voltage, plus every other column. "
     "Can be hundreds of MB; to skip it, uncheck the source in Import."),
    ("Orion errors (reader orion_erros)", "DTC codes logged by the BMS (become alert L03)."),
    ("Cinergia power supply (reader cinergia)", "Voltage, current and power; the timestamp is only the time of day (the date comes "
     "from another source)."),
    ("MATLAB (.mat, reader mat)", "MATLAB tables (read with mat-io). By default the .csv is preferred when both "
     "exist; for Orion the .mat is preferred (lighter)."),
    ("HIL_v2 (.csv)", "LabVIEW with Spanish names (TEntradaTanque, TSalidaColdP, FlowInTank, DutyCycle…)."),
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
    return (f"<h3>Fields of every rule</h3><table border=1 cellspacing=0 cellpadding=4>{comuns}</table>"
            "<p>* = required.</p><h3>Rule types</h3>" + "".join(out))


def help_html(perfil: profiles.Profile | None = None, ensaio=None) -> str:
    perfil = perfil or profiles.default()
    frozen = getattr(sys, "frozen", False)
    dirs = "".join(f"<li><code>{_e(d)}</code>{' (exists)' if d.is_dir() else ''}</li>" for d in config.search_dirs())
    fmt = "".join(f"<tr><td><b>{_e(a)}</b></td><td>{b}</td></tr>" for a, b in FORMATOS)
    regras = "".join(
        f"<tr style='color:{'#000' if r.get('ativa', True) is not False else '#999'}'><td>{_e(r.get('id'))}</td>"
        f"<td>{_e(rules.TIPOS.get(r.get('tipo'), {}).get('titulo', r.get('tipo')))}</td><td>{_e(r.get('nome'))}</td>"
        f"<td>{_e(r.get('nivel', 'aviso'))}</td><td>{'yes' if r.get('ativa', True) is not False else 'no'}</td></tr>"
        for r in perfil.regras if isinstance(r, dict))
    params = "".join(f"<tr><td><code>{_e(k)}</code></td><td>{_e(v)}</td></tr>" for k, v in perfil.parametros.items())
    funcs = "".join(f"<tr><td><code>{_e(sig)}</code></td><td>{_e(d)}</td></tr>" for sig, d in expr.FUNCOES.values())
    vars_ = "".join(f"<tr><td><code>{_e(k)}</code></td><td>{_e(v)}</td></tr>" for k, v in expr.VARIAVEIS_EXTRA.items())
    fontes = "".join(f"<tr><td><b>{_e(f.nome)}</b></td><td><code>{_e(f.arquivo)}</code></td>"
                     f"<td>{_e(f.leitor or 'from content')}</td><td>{'yes' if f.principal else ''}</td></tr>"
                     for f in model.fontes())
    aberto = (f"<p>Open test: <b>{_e(ensaio.name)}</b> (sources: {_e(', '.join(ensaio.fontes))}), "
              f"{len(ensaio.df.columns) - 1} signals.</p>") if ensaio is not None else ""
    return f"""
<h1>Thermal test dashboard <small>v{_e(__version__)}</small></h1>
<p>Python {_e(platform.python_version())} · {_e(platform.system())} {_e(platform.machine())} ·
{'executable' if frozen else 'running from Python'} · settings folder: <code>{_e(config.user_dir())}</code></p>
{aberto}
<p><b>Contents:</b> 1. Quick guide · 2. How it works · 3. Tests area · 4. Settings area · 5. Rules and
expressions · 6. Files read · 7. Where the settings live · 8. Common problems</p>

<h2>1. Quick guide</h2>
<ol>
<li><b>Tests › 📂 Open folder</b>: choose the folder, whether <b>each folder with data is one test</b> (e.g. DETEBAT,
Pump Tests) or each file is one test (e.g. HIL_v2), and the <b>check profile</b>.</li>
<li>Click a test. In the <b>📥 Import</b> tab check the alignment of the sources in the plot, cut the start and the
end, write the description and notes and click <b>💾 Build unified dataset</b> (or use <b>📥 Import all</b>).
</li>
<li>In the <b>✅ Validation</b> tab the test is checked (preferably on the unified dataset). See <b>Plots</b> and
<b>Alerts</b> (double-clicking an alert jumps to the stretch).</li>
<li><b>🔍 Check all</b> colours the list (red = error, orange = warning, green = ok); <b>📊 Excel summary</b>
puts everything together.</li>
<li>A column shown with its original name (warning L04): add it to the aliases of a signal in
<b>Settings › Signals</b>.</li>
<li>To change what is checked: <b>Settings › Profiles › Duplicate…</b>, adjust parameters and rules in
<b>Checks</b>, test with <b>▶ Test</b> and click <b>💾 Save</b>.</li>
<li>To use the same settings on several computers, point <b>Settings (menu) › Settings
folder…</b> to a folder on OneDrive.</li>
</ol>

<h2>2. How it works</h2>
<p>There are two separate steps: <b>import</b> merges the files into a unified dataset and <b>validation</b>
checks that dataset.</p>
<ol>
<li><b>Reading</b> (<code>leitura.yaml</code>): each file is matched to a <b>data source</b> by its name and read
as a time table.</li>
<li><b>Signals</b> (<code>signals.yaml</code>): each column becomes a <i>signal</i> with a fixed name through the aliases
(e.g. <code>CAUDAL_VOLUM</code> → <code>flow_lpm</code>). The aliases are an order of preference. A column without an alias
keeps its original name.</li>
<li><b>Synchronization</b>: the sources are aligned with the main source by the variation of a common signal (default
<code>V_mod</code>, the battery voltage). In <b>import</b> you check, adjust by hand, cut and write the
<b>unified dataset</b> to the test folder: <code>&lt;test&gt;_unifiedDataset.csv</code> (read by validation),
<code>.mat</code> (MATLAB: <code>S = load(...); T = struct2table(S.unifiedDataset)</code>) and <code>.yaml</code>
(recipe: alignments, cuts, step, description and notes; reimporting reuses it). The columns keep the
original names from the files; a column repeated in two sources gets <code>_&lt;source&gt;</code> at the end.
Without a unified dataset, validation reads and synchronizes the files on the fly (note L01).</li>
<li><b>Checks</b> (chosen profile): the rules run on the signals and raise alerts.
<b>No rule is written in the program</b>: they all live in the profile file.</li>
</ol>
<p>Configured data sources (in the order they are tried):</p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Source</th><th>File (regex)</th><th>Reader</th>
<th>Main</th></tr>{fontes}</table>

<h2>3. Tests area</h2>
<table border=1 cellspacing=0 cellpadding=4>
<tr><td><b>📂 Open folder</b></td><td>Lists the tests in the folder (and subfolders); data is only read when you
click. Here you choose how to group the files and the profile.</td></tr>
<tr><td><b>📥 Import all</b></td><td>Builds the unified dataset of every test in the list (only the ones not
imported, or all of them using each one's saved recipe).</td></tr>
<tr><td><b>🔍 Check all</b></td><td>Reads and checks all of them (OneDrive cloud-only files are downloaded).</td></tr>
<tr><td><b>💾 HTML report</b></td><td>Plots and alerts of the open test in an interactive HTML.</td></tr>
<tr><td><b>📊 Excel summary</b></td><td>One row per checked test and a sheet with all alerts.</td></tr>
<tr><td><b>Check profile</b> (top of the Validation tab)</td><td>Profile used on every test in the list.
Changing it reruns the checks without rereading the files. A profile with errors (e.g. a copy saved by another version) is
left out of the list and flagged next to it.</td></tr>
</table>
<p><b>📥 Import</b>: description and notes of the test; main source; table of sources (use or not, automatic
alignment, manual adjustment in seconds, how it was aligned); plot of the check signal from every source already
shifted, with the grey cut band (drag its edges); resampling step; <b>💾 Build unified
dataset</b>. The <b>Imported</b> column of the list shows ✓ when the test has a dataset.</p>
<p><b>✅ Validation</b>, tabs: <b>Plots</b> (defined in <code>graficos.yaml</code>), <b>Alerts</b>, <b>Summary</b> (characteristics,
data sources and how each was aligned, evaluated rules and why some were not, columns and signals) and
<b>Explore signals</b> (includes the columns without an alias, under their original name).</p>

<h2>4. Settings area</h2>
<p>The tabs follow the path of the data. Each one has a <b>How it works</b> box at the top.</p>
<table border=1 cellspacing=0 cellpadding=4>
<tr><td><b>1. File reading</b></td><td><code>leitura.yaml</code>: extensions, .csv/.mat preference, data
sources (file → source, reader, main) and synchronization.</td></tr>
<tr><td><b>2. Signals</b></td><td><code>signals.yaml</code>: the app's signals and the column names (aliases) of each,
in order of preference.</td></tr>
<tr><td><b>3. Profiles</b></td><td>Name and description of the profile; <b>parameters</b> (named limits) and
<b>variables</b> (named expressions), with a filter and the <b>Used in</b> column.</td></tr>
<tr><td><b>4. Checks</b></td><td>List of the profile's rules: activate, create (➕ New rule), duplicate, delete,
edit in the form and test on the open test. The <b>Profile YAML</b> button shows and edits the whole file.
<b>Open YAML…</b> and <b>Save as YAML…</b> read and write profile files.</td></tr>
<tr><td><b>5. Plots</b></td><td><code>graficos.yaml</code>: plots of the Validation tab and of the report, and signals of the
Excel summary.</td></tr>
</table>
<p>The <i>Default</i> profile and the .yaml files ship with the app. Saving writes a copy to the settings folder (which
then applies); <b>Restore the app's file</b> (or deleting the profile copy) goes back to the original.</p>

<h2>5. Rules and expressions</h2>
<p>Each rule has a <b>type</b> (what the program can do) and fields (what you decide). Hover over
any field in the form to see its explanation.</p>
{_rules_types_html()}
<h3>Expressions</h3>
<p>Names of signals, profile parameters and variables, numbers, <code>+ − * / **</code>,
<code>&lt; &lt;= &gt; &gt;= == !=</code> and Python logic: <code>and</code>, <code>or</code>, <code>not</code>
(<code>&amp;&amp;</code>, <code>||</code>, <code>!</code> are also accepted and, in old profiles, <code>e</code>/<code>ou</code>/<code>não</code>,
which are converted to and/or/not when the profile is opened).
<code>True</code>/<code>False</code>. Examples:</p>
<ul>
<li><code>duty_pct &gt;= duty_min_pct and flow_lpm &gt;= vazao_min_lpm</code></li>
<li><code>not (fluido_parado and medidor_sem_leitura)</code> &nbsp;(same as <code>!(fluido_parado &amp;&amp; medidor_sem_leitura)</code>)</li>
<li><code>abs(media_movel(T_heater_out - T_return, 120)) &lt;= 1</code></li>
<li><code>media(dT_aquecedor) &gt;= aquecedor_subida_min_K</code> (in a stretch rule: computed on each stretch)</li>
<li><code>abs(mediana(x - mediana_de("T_cell_*"))) &lt;= celula_outlier_K</code> (with “for each signal” = <code>T_cell_*</code>)</li>
</ul>
<p>In titles and explanations, <code>{{expression:.1f}}</code> shows a value computed on the alert's stretch, and
<code>{{rotulo}}</code> / <code>{{sinal}}</code> the current signal.</p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Function</th><th>What it does</th></tr>{funcs}</table><p></p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Name</th><th>What it is</th></tr>{vars_}</table>
<p>A rule that uses a signal the test does not have is <i>not evaluated</i> (the reason is in the Summary).</p>

<h3>Profile “{_e(perfil.nome)}”</h3>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Parameter</th><th>Value</th></tr>{params}</table><p></p>
<table border=1 cellspacing=0 cellpadding=4><tr><th>Code</th><th>Type</th><th>Title</th><th>Level</th>
<th>Active</th></tr>{regras}</table>

<h2>6. Files the app reads</h2>
<table border=1 cellspacing=0 cellpadding=4>{fmt}</table>
<p>The reader of each data source is set in <b>Settings › File reading</b>; without it, the format is
detected from the content.</p>

<h2>7. Where the settings live</h2>
<p>Current settings folder: <b><code>{_e(config.user_dir())}</code></b> (change it in the <b>Settings</b> menu).
In it: <code>perfis/*.yaml</code> and, if you changed them, <code>leitura.yaml</code>, <code>signals.yaml</code> and
<code>graficos.yaml</code>.</p>
<p>Reading order (the last one wins): the app's files (<code>{_e(config.PKG_CONFIG)}</code>) and then:</p><ul>{dirs}</ul>

<h2>8. Common problems</h2>
<ul>
<li><b>Windows: “Failed to load Python DLL … python312.dll”</b>: extract the whole zip (with the
<code>_internal</code> folder) before opening the <code>.exe</code>; in the zip's Properties tick <i>Unblock</i>.</li>
<li><b>macOS: “the app can't be opened”</b>: right-click the app → Open (first time only).</li>
<li><b>Opening is slow</b>: OneDrive cloud-only files are downloaded on the fly; Orion logs are large.</li>
<li><b>Rule “not evaluated”</b>: a signal is missing or the “Only if” condition is false; see the reason in the Summary or by
hovering over Checks › On the open test.</li>
<li><b>Column with its original name</b> (warning L04): add the name to the aliases of a signal in Settings › Signals.</li>
<li><b>Source “aligned by the clock only”</b> (warning L02): the source has none of the synchronization signals in common
with the main source; check in the plots or add a signal to <code>sincronizar.sinais</code>.</li>
</ul>
"""
