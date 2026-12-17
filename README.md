# Thermal test dashboard

Desktop app to check the tests of the battery / emulator rig (CMT-UPV). It reads
the files from LabVIEW, the Keysight logger, the Orion BMS, the Cinergia power
supply and `.mat` tables, merges the data sources into one **unified dataset**
per test (import), then checks that dataset and points out suspicious stretches
(validation).

The test files are **never changed**. Import only **creates** the files
`<test>_unifiedDataset.csv/.mat/.yaml` in each test folder.

## Download and open

GitHub builds the executables automatically for every version
(**Actions** tab → latest run → *Artifacts*, or the **Releases** tab for
versions tagged `v*`).

- **Windows**: unzip `PainelEnsaios-windows.zip` and open
  `PainelEnsaios/PainelEnsaios.exe`. The first time, SmartScreen may warn
  ("More info" → "Run anyway").
- **macOS (Apple Silicon)**: unzip `PainelEnsaios-macos-arm64.zip` and, the
  first time, right-click `PainelEnsaios.app` → *Open* (the app is not signed).

Python is not needed.

## How to use

1. **Open folder…**: choose the folder (`Pump Tests`, `DETEBAT Tests`,
   `HIL_v2` or the parent folder), tick whether **each folder with data files is
   one test** (joins its files) or leave it unticked so each file is one test,
   and choose the **check profile**.
2. Click a test. It is read in the background (OneDrive cloud-only files are
   downloaded at that moment).
3. The app has three areas (tabs at the top):
   - **🧪 Tests**: list of tests on the left; on the right **📥 Import**
     (main source, alignment of the sources, cuts, step, description, notes and
     **Build unified dataset**) and **✅ Validation**, with the tabs **Plots**
     (defined in `graficos.yaml`; red/orange bands mark stretches with
     errors/warnings), **Alerts** (double-click moves the plot to the stretch),
     **Summary** (characteristics, data sources and how each was aligned,
     evaluated rules and why some were not, columns and signals) and
     **Explore signals**.
   - **⚙ Settings**: everything the app reads and checks, always stored in
     YAML files, in the order it is used: **1. File reading** (`leitura.yaml`),
     **2. Signals** (`signals.yaml`), **3. Profiles** (parameters and
     variables), **4. Checks** (create, edit and test rules in the form or in
     the YAML) and **5. Plots** (`graficos.yaml`). Each tab has a
     **How it works** box.
   - **❓ Help**: user guide, how the app works, rule types and every
     expression function, file formats and where the files live.
4. **Check all** runs the rules on every test in the folder and colours the
   list (red = error, orange = warning, green = ok).
5. **HTML report** saves an interactive report of the open test that opens in
   any browser. **Excel summary** saves a table with the characteristics and
   alerts of every checked test.

Command line (useful to process many tests):

```
PainelEnsaios importar "<folder>" [--filtro a03] [--sem-orion] [--arquivos] [--refazer] [--principal logger]
PainelEnsaios relatorio "<folder>" -o reports [--filtro a03] [--sem-orion] [--arquivos]
              [--perfil "Profile name" | --perfil my_profile.yaml] [--config <folder>]
```

## Import: unified dataset

Equivalent to `DataProcess.m`: each source is read, aligned with the main source
(automatically by the variation of `V_mod` + manual adjustment in seconds),
cut, resampled at a fixed step (default 1 s, linear) and merged. In the test
folder:

| File | Content |
|---|---|
| `<test>_unifiedDataset.csv` | `Time` (absolute), `t_s` (0 at the cut) and every column of every source with its **original name** (repeated in two sources: `<column>_<source>`). This is what validation reads. |
| `<test>_unifiedDataset.mat` | Same data for MATLAB: `S = load(f); T = struct2table(S.unifiedDataset); TT = table2timetable(T,'RowTimes',datetime(S.inicio)+seconds(T.t_s));` (names as `readtable` makes them, e.g. `PackAmperage_Current_`). |
| `<test>_unifiedDataset.yaml` | Recipe: description, notes, step, cut, automatic and manual offset of each source, alignment warnings and where each column came from. Reimporting reuses it. |

The **main source** (time reference) is chosen in Import; the default is the
one in the recipe or, without a recipe, the one marked `principal: true` in
`leitura.yaml`. Changing the main source recomputes the alignment and resets
the cuts and manual adjustments. On the command line: `importar FOLDER --principal logger`.

Without a unified dataset, validation reads and synchronizes the files on the
fly (note L01).

## Data sources and signals

Each file of a test is matched to a **data source** (LabVIEW, Keysight logger,
Orion, Cinergia supply…) by its name, in `leitura.yaml`:

```yaml
fontes_de_dados:
  labview: {arquivo: 'labview', principal: true}
  logger:  {arquivo: 'logger', leitor: keysight}
  orion:   {arquivo: 'orion', preferir: [.mat, .csv]}
  source:  {arquivo: 'source', leitor: cinergia, janela_s: 3600}
```

`arquivo` is a regular expression on the name; `leitor` gives the format
(without it the app detects it from the content). If the same file exists as
`.csv` and `.mat`, the `.csv` is used. Each source is read as a time table and
its columns become **signals** through the `aliases` in `signals.yaml`, which
are an order of preference (the first alias with data wins). A column without
an alias keeps its original name and raises warning L04.

The sources are synchronized with the **main source** by the variation of a
signal both have (`sincronizar.sinais`, default `V_mod`, the battery voltage),
within ±`janela_s` of what the clocks say, and merged on the main source's time
axis. A test has a battery when it has cell columns.

## Check profiles

A **profile** (`.yaml` file) says which rules run, with which limits and
level. It is chosen by hand when opening the folder (or at the top of the
Validation tab) and applies to every test in the list. The *Default* profile
ships with the app; to change it use **Duplicate** (or save: the app writes a
copy with the same name to the settings folder; **Delete** the copy to go back
to the original).

**No rule is written in the program.** The code only knows how to run generic
rule types; every concrete rule (codes, titles, limits, messages) lives in the
profile. A profile has `parametros` (named limits), `variaveis` (named
expressions) and `regras` (rules):

| Type | What it does |
|---|---|
| `faixa` | a signal/expression must stay between min and max |
| `condicao` | when A holds, B must hold (per stretch) |
| `trechos` | each stretch where A holds is judged as a whole (e.g. heater on → outlet rises) |
| `ensaio` | a condition on the whole test (means, maximums, rises) |
| `causa_efeito` | if A happens, signal B must rise/fall within a time |
| `sinais_obrigatorios` | signals that must exist |
| `notas_leitura` | reader warnings, alignment, columns without a signal and Orion errors |

Common fields: `se` (only runs if the condition holds), `para_cada` (repeats
the rule for each signal matching a pattern, e.g. `T_*`; the signal becomes
`x`), `mensagem` with `{expression:format}`. The full list of functions and
variables is in Help and in Settings › Profiles.

Expressions are written as in Python: `and`, `or`, `not`, `True`/`False`,
`+ - * / ** %` and comparisons (e.g. `not (fluido_parado and medidor_sem_leitura)`).
`!`, `&&`, `||` also work. Old profiles written with `e` / `ou` / `não` still
load and are converted to `and` / `or` / `not` when opened. In the Profiles tab,
each table has a filter and a **Used in** column showing which rules and
variables use each parameter and variable ("not used" = can be removed).

## Settings folder

**Settings → Settings folder…** chooses where the app stores profiles
(`perfis/*.yaml`) and the edited files. A folder on OneDrive keeps the same
settings on both computers. Default: `~/.painel_ensaios/`.

## Settings (without touching the code)

The files live in `src/painel_ensaios/config/`. To change something without
rebuilding, copy the file to a `painel_config/` folder next to the executable,
to `~/.painel_ensaios/` or to the settings folder chosen in the app, and edit
only the keys you want: they override the originals. All of them can be edited
in the app (Settings area).

| File | What it controls |
|---|---|
| `leitura.yaml` | Data sources (file → source, reader, main), preferred extensions, synchronization and time zone. |
| `signals.yaml` | The single signal scheme and the **aliases** in order of preference. New or renamed column → add an alias. |
| `graficos.yaml` | Panels of the Plots tab and of the HTML report. |
| `perfis/*.yaml` | Profiles: parameters, variables and all the rules. |

## What the Default profile checks

| Code | Rule |
|---|---|
| L01–L03 | Reading notes, uncertain alignment between data sources, Orion errors (DTC CSV). |
| L04 | Columns without a defined signal (they keep their original name). |
| Q01 | Expected signals missing (with and without battery). |
| Q02 | Sentinel values 9.9e37 (open sensor). |
| Q03 | Column always zero (e.g. flow not recorded). |
| Q04/Q05 | Time not increasing; gaps in the acquisition. |
| Q06 | Values outside the physical range. |
| Q07 | Sudden temperature jumps. |
| Q08 | Stuck sensor (or a column that holds a setpoint). |
| Q10 | Flow meter not reading (constant; −5 L/min = 0 V at the meter). |
| F01 | Duty on (≥ `aquecedor_duty_teste_pct`), but the heater outlet does not rise `aquecedor_subida_min_K` above the return. |
| F03 | ΔT across the heater with duty 0 (offset or wrong sensor). |
| F04 | Pump on without flow. |
| F05 | Chiller valve open without cooling. |
| F06 | Offset between loop sensors at isothermal rest. |
| F07/F08 | Cell sensor off the pattern; large spread between cells. |
| F09 | Cold plate ΔT with a sign inconsistent with the battery temperature (swapped sensors?). |
| F10 | Orion with an active error during the test. |
| F11 | Real circulation vs. flow meter: error if there are signs of circulation while the meter reads nothing (F11); warning if the fluid looks stagnant (F11b); info if there is no clear effect (F11c). |

## Time alignment

LabVIEW only stores a relative counter. Without another source with a clock,
the start is estimated from the file's modification time (end of recording)
minus the duration. With other sources, each one is aligned to the main source
by correlating the changes of `V_mod` (or `flow_lpm`) and, if the main source
has no clock, it inherits the clock of a well-correlated source. The Cinergia
supply only has the time of day (it inherits the date); in a032 its clock is
~54 min ahead of LabVIEW, so its window is ±1 h.

## Open points

- Which sensor measures the heater inlet in the old loop (currently `T_RETORNO`).
- What `T1`–`T4` are in the old files without a header (a002, a015, p001–p004).
- Side (coolant or chiller) of `T_SAL_ENFRIA`/`T_ENTR_ENFRIA` and `TEntradaEuroK`/`TSalidaEurok`.

## Development

```
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest                 # tests with synthetic files in the real formats
python -m painel_ensaios                     # opens the app
pyinstaller packaging/painel.spec --noconfirm   # local executable in dist/
```

To publish a version: `git tag v0.6.0 && git push --tags`. GitHub builds the
executables and attaches them to the release.

Layout: `io/readers.py` (formats), `schema.py` (aliases), `model.py`
(discovery, loading, merging files), `sync.py` (alignment), `ingest.py`
(import), `expr.py` (expressions), `rules.py` (rule types), `checks.py`
(rules), `panels.py` (plots), `report.py` (HTML), `gui/app.py` (app).
