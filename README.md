# Painel de ensaios térmicos

App desktop para conferir os ensaios do rig bateria / emulador (CMT-UPV): lê os
arquivos do LabVIEW, do logger Keysight, do BMS Orion, da fonte Cinergia e as
tabelas `.mat`, junta as fontes de dados num **dataset unificado** por ensaio
(importação) e depois verifica esse dataset e aponta trechos suspeitos
(validação).

Os arquivos dos ensaios **nunca são alterados**. A importação só **cria**, na
pasta de cada ensaio, os arquivos `<ensaio>_unifiedDataset.csv/.mat/.yaml`.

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

1. **Abrir pasta…**: escolha a pasta (`Pump Tests`, `DETEBAT Tests`,
   `HIL_v2` ou a pasta-mãe), marque se **cada pasta com arquivos de dados é um
   ensaio** (junta os arquivos dela) ou deixe desmarcado para cada arquivo ser
   um ensaio, e escolha o **perfil de verificação**.
2. Clique num ensaio. Ele é lido em segundo plano (arquivos que estão só na
   nuvem do OneDrive são baixados nessa hora).
3. O app tem três áreas (abas no alto):
   - **🧪 Ensaios**: lista de ensaios à esquerda; à direita **📥 Importação**
     (alinhamento das fontes, cortes, passo, descrição, observações e
     **Gerar dataset unificado**) e **✅ Validação**, com as abas **Gráficos** (definidos
     em `graficos.yaml`; faixas vermelhas/laranja marcam trechos com
     erro/aviso), **Alertas** (duplo clique leva o gráfico ao trecho),
     **Resumo** (características, fontes de dados e como cada uma foi
     alinhada, regras avaliadas e por que algumas não foram, colunas e sinais)
     e **Explorar sinais**.
   - **⚙ Configuração**: tudo o que o app lê e verifica, sempre gravado em
     arquivos YAML, na ordem em que é usado: **1. Leitura de arquivos**
     (`leitura.yaml`), **2. Sinais** (`signals.yaml`), **3. Perfis**
     (parâmetros e variáveis), **4. Verificações** (criar, editar e testar
     regras pelo formulário ou no YAML) e **5. Gráficos** (`graficos.yaml`).
     Cada aba tem uma caixa **Como funciona**.
   - **❓ Ajuda**: guia de uso, como o app funciona, tipos de regra e todas as
     funções das expressões, formatos lidos e onde ficam os arquivos.
4. **Verificar todos** roda as regras em todos os ensaios da pasta e pinta a
   lista (vermelho = erro, laranja = aviso, verde = ok).
5. **Relatório HTML** salva um relatório interativo do ensaio aberto, que abre
   em qualquer navegador. **Resumo Excel** salva uma tabela com as
   características e os alertas de todos os ensaios verificados.

Linha de comando (útil para processar muitos ensaios):

```
PainelEnsaios importar "<pasta>" [--filtro a03] [--sem-orion] [--arquivos] [--refazer]
PainelEnsaios relatorio "<pasta>" -o relatorios [--filtro a03] [--sem-orion] [--arquivos]
              [--perfil "Nome do perfil" | --perfil meu_perfil.yaml] [--config <pasta>]
```

## Importação: dataset unificado

Equivale ao `DataProcess.m`: cada fonte é lida, alinhada com a principal
(automático pela variação de `V_mod` + ajuste manual em segundos), cortada,
reamostrada num passo fixo (padrão 1 s, linear) e unida. Na pasta do ensaio:

| Arquivo | Conteúdo |
|---|---|
| `<ensaio>_unifiedDataset.csv` | `Time` (absoluto), `t_s` (0 no corte) e todas as colunas de todas as fontes com os **nomes originais** (repetida em duas fontes: `<coluna>_<fonte>`). É o que a validação lê. |
| `<ensaio>_unifiedDataset.mat` | Mesmos dados para o MATLAB: `S = load(f); T = struct2table(S.unifiedDataset); TT = table2timetable(T,'RowTimes',datetime(S.inicio)+seconds(T.t_s));` (nomes como o `readtable` faz, ex. `PackAmperage_Current_`). |
| `<ensaio>_unifiedDataset.yaml` | Receita: descrição, observações, passo, corte, deslocamento automático e manual de cada fonte, alertas de alinhamento e de onde veio cada coluna. Reimportar reaproveita. |

A **fonte principal** (referência de tempo) é escolhida na Importação; o
padrão é a da receita ou, sem receita, a marcada com `principal: true` em
`leitura.yaml`. Trocar a principal recalcula o alinhamento e zera cortes e
ajustes manuais. Na linha de comando: `importar PASTA --principal logger`.

Sem dataset unificado a validação lê e sincroniza os arquivos na hora (nota L01).

## Fontes de dados e sinais

Cada arquivo de um ensaio é ligado a uma **fonte de dados** (LabVIEW, logger
Keysight, Orion, fonte Cinergia…) pelo nome, em `leitura.yaml`:

```yaml
fontes_de_dados:
  labview: {arquivo: 'labview', principal: true}
  logger:  {arquivo: 'logger', leitor: keysight}
  orion:   {arquivo: 'orion', preferir: [.mat, .csv]}
  source:  {arquivo: 'source', leitor: cinergia, janela_s: 3600}
```

`arquivo` é uma expressão regular sobre o nome; `leitor` diz o formato (sem ele
o app reconhece pelo conteúdo). Se o mesmo arquivo existe em `.csv` e `.mat`,
vale o `.csv`. Cada fonte é lida como uma tabela no tempo e as colunas viram
**sinais** pelos `aliases` de `signals.yaml`, que são uma ordem de preferência
(o primeiro alias com dados ganha). Coluna sem alias fica com o nome original e
gera o aviso L04.

As fontes são sincronizadas com a **principal** pela variação de um sinal que
as duas têm (`sincronizar.sinais`, padrão `V_mod`, a tensão da bateria), numa
janela de ±`janela_s` em torno do que os relógios dizem, e unidas no eixo de
tempo da principal. O ensaio tem bateria quando existem colunas de células.

## Perfis de verificação

Um **perfil** (arquivo `.yaml`) diz quais regras rodam, com que limites e
nível. É escolhido à mão ao abrir a pasta (ou na barra da área Ensaios) e vale
para todos os ensaios da lista. O perfil *Padrão* vem com o app; para mudá-lo
use **Duplicar** (ou salve: o app grava uma cópia com o mesmo nome na pasta de
configuração; **Excluir** a cópia volta ao original).

**Nenhuma regra está escrita no programa.** O código só sabe executar tipos
genéricos de regra; todas as regras concretas (códigos, títulos, limites,
mensagens) estão no perfil. Um perfil tem `parametros` (limites com nome),
`variaveis` (expressões com nome) e `regras`:

| Tipo | O que faz |
|---|---|
| `faixa` | sinal/expressão deve ficar entre mín e máx |
| `condicao` | quando A vale, B deve valer (por trechos) |
| `trechos` | cada trecho em que A vale é julgado por inteiro (ex. aquecedor ligado → saída sobe) |
| `ensaio` | uma condição sobre o ensaio inteiro (médias, máximos, subidas) |
| `causa_efeito` | se A ocorre, o sinal B deve subir/descer dentro de um tempo |
| `sinais_obrigatorios` | sinais que devem existir |
| `notas_leitura` | avisos do leitor, do alinhamento, colunas sem sinal e erros do Orion |

Campos comuns: `se` (só roda se a condição vale), `para_cada` (repete a
regra para cada sinal que casa com um padrão, ex. `T_*`; o sinal vira `x`),
`mensagem` com `{expressão:formato}`. A lista completa de
funções e variáveis está na aba Ajuda e em Configuração › Perfis.

As expressões se escrevem como em Python: `and`, `or`, `not`, `True`/`False`,
`+ - * / ** %` e comparações (ex. `not (fluido_parado and medidor_sem_leitura)`).
Também valem `!`, `&&`, `||` e, por compatibilidade com perfis antigos,
`e` / `ou` / `não`. Na aba Perfis, a coluna **Usado em** mostra que regras e
variáveis usam cada parâmetro e variável ("não usado" = pode sair).

## Pasta de configuração

**Configuração → Pasta de configuração…** escolhe onde o app grava perfis
(`perfis/*.yaml`) e os arquivos editados. Uma pasta no OneDrive deixa a mesma
configuração nos dois computadores. Padrão: `~/.painel_ensaios/`.

## Configuração (sem mexer no código)

Os arquivos ficam em `src/painel_ensaios/config/`. Para mudar algo sem
recompilar, copie o arquivo para uma pasta `painel_config/` ao lado do
executável, para `~/.painel_ensaios/` ou para a pasta de configuração escolhida
no app, e edite só as chaves que quiser: elas sobrepõem as originais. Todos podem ser
editados no app (área Configuração).

| Arquivo | O que controla |
|---|---|
| `leitura.yaml` | Fontes de dados (arquivo → fonte, leitor, principal), extensões preferidas, sincronização e fuso horário. |
| `signals.yaml` | Esquema único de sinais e os **aliases** em ordem de preferência. Coluna nova ou renomeada → acrescente um alias. |
| `graficos.yaml` | Painéis da aba Gráficos e do relatório HTML. |
| `perfis/*.yaml` | Perfis: parâmetros, variáveis e todas as regras. |

## O que o perfil Padrão verifica

| Código | Regra |
|---|---|
| L01–L03 | Notas de leitura, alinhamento incerto entre fontes de dados, erros do Orion (CSV de DTC). |
| L04 | Colunas sem sinal definido (ficam com o nome original). |
| Q01 | Sinais esperados ausentes (com e sem bateria). |
| Q02 | Valores sentinela 9,9e37 (sensor aberto). |
| Q03 | Coluna sempre zero (ex. vazão não registrada). |
| Q04/Q05 | Tempo não crescente; buracos na aquisição. |
| Q06 | Valores fora da faixa física. |
| Q07 | Saltos bruscos de temperatura. |
| Q08 | Sensor travado (ou coluna que guarda um setpoint). |
| Q10 | Medidor de vazão sem leitura (constante; −5 L/min = 0 V no medidor). |
| F01 | Duty ligado (≥ `aquecedor_duty_teste_pct`), mas a saída do aquecedor não sobe `aquecedor_subida_min_K` acima do retorno. |
| F03 | ΔT no aquecedor com duty 0 (offset ou sensor errado). |
| F04 | Bomba ligada sem vazão. |
| F05 | Válvula do chiller aberta sem resfriamento. |
| F06 | Offset entre sensores do laço em repouso isotérmico. |
| F07/F08 | Sensor de célula fora do padrão; dispersão grande entre células. |
| F09 | ΔT da cold plate com sinal incoerente com a temperatura da bateria (sensores trocados?). |
| F10 | Orion com erro ativo durante o ensaio. |
| F11 | Circulação real vs. medidor de vazão: erro se há sinais de circulação com o medidor sem leitura (F11); aviso se o fluido parece parado (F11b); info se não há efeito claro (F11c). |

## Alinhamento temporal

O LabVIEW grava só um contador relativo. Sem outra fonte com relógio, o início
é estimado pela data de modificação do arquivo (fim da gravação) menos a
duração. Com outras fontes, cada uma é alinhada à principal pela correlação das
variações de `V_mod` (ou `flow_lpm`) e, se a principal não tem relógio, ela herda
o relógio de uma fonte bem correlacionada. A fonte Cinergia só tem a hora do dia
(herda a data); no a032 o relógio dela está ~54 min adiantado em relação ao
LabVIEW, por isso a janela dela é de ±1 h.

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

Para publicar uma versão: `git tag v0.5.0 && git push --tags`. O GitHub gera
os executáveis e anexa à release.

Estrutura: `io/readers.py` (formatos), `schema.py` (aliases), `model.py`
(descoberta, carregamento, junção de arquivos), `sync.py` (alinhamento),
`ingest.py` (importação), `expr.py` (expressões), `rules.py` (tipos de regra), `checks.py` (regras), `panels.py` (gráficos),
`report.py` (HTML), `gui/app.py` (app).
