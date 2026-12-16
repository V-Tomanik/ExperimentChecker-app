# Painel de ensaios térmicos

App desktop para conferir os ensaios do rig bateria / emulador (CMT-UPV): lê os
arquivos do LabVIEW, do logger Keysight, do BMS Orion, da fonte Cinergia e as
tabelas `.mat`, junta tudo num esquema único de sinais, calcula as trocas de
calor e aponta trechos suspeitos.

Os arquivos dos ensaios **nunca são alterados**: o painel só lê.

## Baixar e abrir

Os executáveis são gerados automaticamente pelo GitHub a cada versão
(aba **Actions** → execução mais recente → *Artifacts*, ou aba **Releases**
para versões marcadas com `v*`).

- **Windows**: descompacte `PainelEnsaios-windows.zip` e abra
  `PainelEnsaios/PainelEnsaios.exe`. Na primeira vez o SmartScreen pode avisar
  ("Mais informações" → "Executar assim mesmo").
- **macOS (Apple Silicon)**: descompacte `PainelEnsaios-macos-arm64.zip` e,
  na primeira vez, clique com o botão direito em `PainelEnsaios.app` → *Abrir*
  (o app não é assinado).

Não é preciso ter Python instalado.

## Como usar

1. **Abrir pasta…** e escolha uma pasta com ensaios (`Pump Tests`,
   `DETEBAT Tests`, `HIL_v2`, ou a pasta-mãe de todas). Pastas que começam com
   `aNNN`/`pNNN` contam como um ensaio; fora delas, cada arquivo de dados é um
   ensaio.
2. Clique num ensaio. Ele é lido em segundo plano (arquivos que estão só na
   nuvem do OneDrive são baixados nessa hora).
3. Abas:
   - **Gráficos**: temperaturas do laço, bateria/tanque (faixa mín–máx das
     células, sem os sensores defeituosos), atuadores e vazão, trocas de calor
     (W e kJ acumulado) e sinais elétricos. Faixas vermelhas/laranja marcam
     trechos com erro/aviso. Sinais com "(?)" têm mapeamento a confirmar.
   - **Alertas**: duplo clique num alerta leva o gráfico até o trecho.
   - **Resumo**: características do ensaio, energias, regras avaliadas,
     arquivos usados e mapeamento de colunas.
   - **Explorar sinais**: escolha livre de qualquer sinal.
4. **Verificar todos** roda as regras em todos os ensaios da pasta e pinta a
   lista (vermelho = erro, laranja = aviso, verde = ok).
5. **Relatório HTML** salva um relatório interativo do ensaio aberto, que abre
   em qualquer navegador. **Resumo Excel** salva uma tabela com as
   características e os alertas de todos os ensaios verificados.

Linha de comando (útil para processar muitos ensaios):

```
PainelEnsaios relatorio "<pasta>" -o relatorios [--filtro a03] [--sem-orion]
```

## Configuração (sem mexer no código)

Os arquivos ficam em `src/painel_ensaios/config/`. Para mudar algo sem
recompilar, copie o arquivo para uma pasta `painel_config/` ao lado do
executável (ou para `~/.painel_ensaios/`) e edite só as chaves que quiser:
elas sobrepõem as originais.

| Arquivo | O que controla |
|---|---|
| `signals.yaml` | Esquema único de sinais e os **aliases** (nomes de coluna de cada arquivo). Coluna nova ou renomeada → acrescente um alias. |
| `thermal.yaml` | Propriedades do glicol 50/50, potência nominal do aquecedor, **elementos** de troca de calor (sensores de entrada/saída e vazão) e balanços. |
| `rules.yaml` | Limites de todas as regras de alerta. |

## O que é verificado

| Código | Regra |
|---|---|
| L01–L03 | Notas de leitura, alinhamento incerto com Orion/fonte, erros do Orion (CSV de DTC). |
| Q01 | Sinais esperados ausentes para o tipo de ensaio. |
| Q02 | Valores sentinela 9,9e37 (sensor aberto). |
| Q03 | Coluna sempre zero (ex. vazão não registrada). |
| Q04/Q05 | Tempo não crescente; buracos na aquisição. |
| Q06 | Valores fora da faixa física. |
| Q07 | Saltos bruscos de temperatura. |
| Q08 | Sensor travado (ou coluna que guarda um setpoint). |
| Q09 | T ambiente medida diferente da TA do nome do ensaio. |
| Q10 | Medidor de vazão sem leitura (constante; −5 L/min = 0 V no medidor). |
| F01 | Duty ligado, mas a temperatura de saída do aquecedor não sobe. |
| F02 | Potência medida no aquecedor vs. duty × potência nominal. |
| F03 | ΔT no aquecedor com duty 0 (offset ou sensor errado). |
| F04 | Bomba ligada sem vazão. |
| F05 | Válvula do chiller aberta sem resfriamento. |
| F06 | Offset entre sensores do laço em repouso isotérmico. |
| F07/F08 | Sensor de célula fora do padrão; dispersão grande entre células. |
| F09 | ΔT da cold plate com sinal incoerente com a temperatura da bateria (sensores trocados?). |
| F10 | Orion com erro ativo durante o ensaio. |
| F11 | Circulação real vs. medidor de vazão: compara a variação da entrada da cold plate e o quanto as células se afastam do fluido. Erro se há sinais de circulação com o medidor sem leitura; aviso se o nome diz CF mas o fluido parece parado. |
| B01 | Resíduo dos balanços de energia configurados. |

## Alinhamento temporal

O LabVIEW grava só um contador relativo. O início é estimado pela data de
modificação do arquivo (fim da gravação) menos a duração e refinado pela
correlação das variações de tensão do pack (`V_MOD` × tensão do Orion) numa
janela de ±10 min. O logger Keysight e o Orion têm relógio próprio; a fonte
Cinergia só tem a hora do dia e herda a data dos outros arquivos.

## Pontos a confirmar

- Qual sensor mede a entrada do aquecedor no laço antigo (hoje `T_RETORNO`).
- O que são `T1`–`T4` nos arquivos antigos sem cabeçalho (a002, a015, p001–p004).
- Lado (coolant ou chiller) de `T_SAL_ENFRIA`/`T_ENTR_ENFRIA` e `TEntradaEuroK`/`TSalidaEurok`.

## Desenvolvimento

```
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest                 # testes com arquivos sintéticos nos formatos reais
python -m painel_ensaios                     # abre o app
pyinstaller packaging/painel.spec --noconfirm   # executável local em dist/
```

Para publicar uma versão: `git tag v0.1.1 && git push --tags`. O GitHub gera
os executáveis e anexa à release.

Estrutura: `io/readers.py` (formatos), `schema.py` (aliases), `model.py`
(descoberta, carregamento, junção de arquivos), `sync.py` (alinhamento),
`heat.py` (Q = ṁ·cp·ΔT), `checks.py` (regras), `panels.py` (gráficos),
`report.py` (HTML), `gui/app.py` (app).
