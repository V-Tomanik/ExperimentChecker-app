"""Linha de comando.

    painel-ensaios                       abre o app
    painel-ensaios importar PASTA [--arquivos] [--sem-orion] [--filtro a03] [--refazer] [--principal FONTE] [--config PASTA]
    painel-ensaios relatorio PASTA -o SAIDA [--arquivos] [--sem-orion] [--filtro a03]
                         [--perfil NOME|ARQUIVO.yaml] [--config PASTA]
"""
from __future__ import annotations

import argparse
import re
import sys
import warnings
from pathlib import Path

import pandas as pd


def cmd_relatorio(args) -> int:
    from . import checks, config, model, profiles, report

    warnings.filterwarnings("ignore")
    if args.config:
        config.set_user_dir(Path(args.config))
    perfil = None
    if args.perfil:
        pf = Path(args.perfil)
        if pf.suffix.lower() in (".yaml", ".yml") and pf.is_file():
            data = config.read_yaml(pf)
            errs = profiles.validate(data)
            if errs:
                print("Profile with problems:\n- " + "\n- ".join(errs))
                return 2
            perfil = profiles.Profile(data, pf)
        elif profiles.get(args.perfil) is not None:
            perfil = args.perfil
        else:
            print(f"Profile not found: {args.perfil}. Available: "
                  + ", ".join(p.nome for p in profiles.list_profiles()))
            return 2
    out = Path(args.saida)
    out.mkdir(parents=True, exist_ok=True)
    refs = model.discover(Path(args.pasta), por_pasta=not args.arquivos)
    if args.filtro:
        refs = [r for r in refs if re.search(args.filtro, r.name, re.I)]
    print(f"{len(refs)} test(s) found in {args.pasta}")
    resumo, alertas = [], []
    for i, ref in enumerate(refs, 1):
        print(f"[{i}/{len(refs)}] {ref.name} ... ", end="", flush=True)
        try:
            e = model.load(ref, with_orion=not args.sem_orion)
            rep = checks.run(e, perfil=perfil)
            report.save_html(rep, out / f"{_safe(ref.name)}.html")
            resumo.append(checks.summary(rep))
            for a in rep.alerts:
                alertas.append({"ensaio": ref.name, **a.as_dict()})
            print(f"{rep.count('erro')} error(s), {rep.count('aviso')} warning(s)")
        except Exception as ex:  # noqa: BLE001
            resumo.append({"ensaio": ref.name, "pasta": str(ref.folder), "falha_leitura": str(ex)})
            print(f"FAILED: {ex}")
    rs, al = pd.DataFrame(resumo), pd.DataFrame(alertas)
    try:
        with pd.ExcelWriter(out / "test_summary.xlsx") as xw:
            checks.em_ingles(rs).to_excel(xw, sheet_name="summary", index=False)
            checks.em_ingles(al).to_excel(xw, sheet_name="alerts", index=False)
    except ModuleNotFoundError:
        checks.em_ingles(rs).to_csv(out / "summary.csv", index=False, sep=";", decimal=",")
        checks.em_ingles(al).to_csv(out / "alerts.csv", index=False, sep=";", decimal=",")
    print(f"Reports in {out}")
    return 0


def cmd_importar(args) -> int:
    from . import config, ingest, model

    warnings.filterwarnings("ignore")
    if args.config:
        config.set_user_dir(Path(args.config))
    refs = model.discover(Path(args.pasta), por_pasta=not args.arquivos)
    if args.filtro:
        refs = [r for r in refs if re.search(args.filtro, r.name, re.I)]
    if not args.refazer:
        refs = [r for r in refs if not ingest.existe(r)]
    print(f"{len(refs)} test(s) to import in {args.pasta}")
    falhas = 0
    for i, ref in enumerate(refs, 1):
        print(f"[{i}/{len(refs)}] {ref.name} ... ", end="", flush=True)
        try:
            p = ingest.importar(ref, with_orion=not args.sem_orion, principal=args.principal)
            print(p["csv"].name)
        except Exception as ex:  # noqa: BLE001
            falhas += 1
            print(f"FAILED: {ex}")
    return 1 if falhas else 0


def _safe(name: str) -> str:
    return re.sub(r"[^\w.\-]+", "_", name)


def main(argv=None) -> int:
    # executável sem console (PyInstaller --windowed): stdout/stderr podem ser None
    import os
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    argv = sys.argv[1:] if argv is None else argv
    argv = [a for a in argv if not a.startswith("-psn_")]   # argumento que o macOS passa ao .app
    p = argparse.ArgumentParser(prog="painel-ensaios", description="Thermal test dashboard")
    sub = p.add_subparsers(dest="cmd")
    r = sub.add_parser("relatorio", help="builds HTML reports and a summary of every test in a folder")
    r.add_argument("pasta")
    r.add_argument("-o", "--saida", default="relatorios")
    r.add_argument("--filtro", help="regular expression on the test name")
    r.add_argument("--sem-orion", action="store_true", help="does not read the Orion logs (faster)")
    r.add_argument("--arquivos", action="store_true",
                   help="each data file is one test (default: each folder with data is one test)")
    r.add_argument("--perfil", help="name of a profile or a .yaml file (default: Default)")
    r.add_argument("--config", help="settings folder (perfis/ and the .yaml files)")
    m = sub.add_parser("importar", help="builds the unified dataset (<test>_unifiedDataset .csv/.mat/.yaml) "
                                         "in each test folder")
    m.add_argument("pasta")
    m.add_argument("--filtro", help="regular expression on the test name")
    m.add_argument("--sem-orion", action="store_true", help="does not read the Orion logs")
    m.add_argument("--arquivos", action="store_true", help="each data file is one test")
    m.add_argument("--principal", default=None,
                   help="source used as the time reference (e.g. logger); default: the one in the recipe or in the settings")
    m.add_argument("--refazer", action="store_true",
                   help="also reimports the ones already imported (uses each one's saved recipe)")
    m.add_argument("--config", help="settings folder")
    sub.add_parser("app", help="opens the app (default)")
    args = p.parse_args(argv)
    if args.cmd == "relatorio":
        return cmd_relatorio(args)
    if args.cmd == "importar":
        return cmd_importar(args)
    from .gui.app import run_app
    return run_app()


if __name__ == "__main__":
    sys.exit(main())
