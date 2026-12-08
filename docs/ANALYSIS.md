# Análise do SpiderBot

O SpiderBot (também chamado de MemeBot no código) simula compra e venda de memecoins na Solana. Não assina transação, não guarda chave de carteira e, na versão que já estava no repositório, só opera em paper. Não há modelo de machine learning: a “inteligência” é um conjunto de regras e pontuações.

Esta nota descreve como o bot antigo funciona, onde ele é frágil, por que ele pesa num Droplet pequeno, e o que a versão nova muda. Os números de backtest e de memória abaixo foram medidos nesta máquina. Não são previsão de lucro.

## O que ele faz hoje

O fluxo mora quase todo em `spiderbot/bot.py` (7.747 linhas, 479.551 bytes). Quatro peças conversam entre si:

1. **Scanner.** Lê perfis e boosts recentes da DexScreener e, em observação, pools novas do GeckoTerminal. Tokens que só o GeckoTerminal acha são analisados e gravados, mas não geram proposta.
2. **Analista.** Dá uma nota de 0 a 100 com liquidez, relação market cap/liquidez, idade do par, volume, pressão de compra, momento, acumulação agregada e RugCheck. Filtros eliminam par novo demais, antigo demais, liquidez baixa, market cap fora da faixa, volume fraco, pouca transação, pump e queda forte em 5 minutos.
3. **Executor.** Em paper, simula a compra com slippage, impacto e taxa. Cada compra pede confirmação manual (terminal, dashboard local ou Telegram), com proposta que expira. Há um modo automático, só paper, que aprova sozinho.
4. **Risco.** Marca stop, alvo, trailing, tempo máximo e sinais de rug (liquidez sumindo ou preço despencando). Com posição aberta, o preço de venda pode vir do Jupiter a cada poucos segundos.

Em volta disso existem laboratório (`laboratorio.py`, `python bot.py --analisar`), diário de paper, auditoria, dashboard privado em `assets/dashboard_neural.html`, página pública só de leitura e módulos de carteira (decoder de swap, ranking, smart money). A auditoria de integração já registrada no repositório continua valendo: smart money, monitor de carteira e o detector de entrada antecipada **não decidem** a compra do executor.

Fontes públicas, sem ordem real: DexScreener, GeckoTerminal, RugCheck, Jupiter (cotação) e RPC Solana (holders e mint, só leitura). Segredos opcionais ficam em variável de ambiente ou em `chaves_locais.json`, que o Git ignora. Não achei chave privada nem token real no código versionado.

## O que já está bem

- O modo operacional exige `mode=paper` e `live_trading_enabled=false`. Sem isso, compra nova é bloqueada.
- Teto de 5 EUR por ordem, no máximo 5 posições, slippage aprovado até 3%, uma instância por arquivo de estado.
- Liquidez ausente não é tratada como rug, e o par que some só vira perda total com confirmação e sem cotação no Jupiter.
- O dashboard antigo escuta em `127.0.0.1`.
- Há uma suíte grande de testes em torno do paper, da confirmação manual e dos decoders.

## Fraquezas e riscos

**O backtest não testa a estratégia.** `backtest_csv.py` compra todo mint na primeira linha do CSV, vende no stop, no alvo ou no fim dos dados, e para. Não calcula Sharpe nem drawdown da curva de capital. Não dá para saber se a nota 0–100 ajuda.

**A nota mistura os mesmos sinais várias vezes.** Pressão de compra, momento e acumulação olham compras/vendas e variação de preço. O componente de momento é dividido por 2 no fim (o comentário diz 0–10; na conta ele entra com no máximo 5) para a soma caber em 100. É heurística, não um modelo treinado, e não foi provada fora da amostra.

**RugCheck bruto pode parecer seguro.** Se a API não manda `score_normalised`, o bot antigo faz `min(100, score_bruto / 100)`. Um score bruto alto (pior) vira um número baixo e pode passar do teto de 60. A versão nova ignora o score bruto e só aceita `score_normalised` entre 0 e 100. Sem isso, o token não é comprado.

**O Spider Boost fura o teto de posições.** Com `modo_furia.json` ativo, a pontuação mínima cai para 65 e o limite sobe para 10 posições, acima do máximo de 5 da política paper. Continua em paper, mas afrouxa o risco por um arquivo solto, fora da config validada.

**Módulos novos não fecham o ciclo.** Smart money, ranking de carteira e early entry são consultivos. Quem olha a pasta pode achar que a decisão já usa fluxo de carteiras. Não usa.

**Config de exemplo não entra no Git.** O `.gitignore` libera `config_operacoes.example.json` só na raiz do repositório. O arquivo que o README manda copiar, dentro de `spiderbot/`, não está versionado. O bot sobe, mas bloqueia compra nova até alguém criar o JSON na mão.

**Operação e apresentação estão no mesmo processo gigante.** Scanner, risco, Telegram, HTML e laboratório compartilham estado. Um erro de dado é engolido em vários pontos (o HTTP devolve `None`). O log é texto plano, não JSON.

**Não há execução real, e isso é proposital.** Qualquer “ir ao vivo” teria de nascer de um adaptador de carteira revisado, com teto e trava. A versão nova recusa `mode=live` e `live_trading_enabled=true` na largada. Não existe caminho escondido que envie transação.

## Por que o bot antigo fica pesado

Não é biblioteca de ML. O `requirements.txt` só pede `requests`. O peso vem de processo, polling e dado que não para de crescer. Medido no repositório:

| Peça | Tamanho |
|---|---|
| `bot.py` | 479.551 bytes |
| `assets/dashboard_neural.html` | 413.412 bytes |

O HTML do dashboard puxa Three.js e vários passes de pós-processamento (incluindo bloom) de um CDN, e mantém `requestAnimationFrame` para uma esfera 3D. No celular isso gasta CPU e bateria. O painel ainda consulta o bot a cada 5 segundos.

No servidor, o desenho antigo faz o seguinte ao mesmo tempo:

- Três serviços systemd: o bot (tmux + `correr.sh`, que religa o processo para sempre), a página pública e o modo sombra.
- A página pública pede `/api/estado` e pode ler até 5 MB a cada 2 segundos.
- O modo sombra pede cotação ao Jupiter a cada 15 segundos.
- Com posição aberta, o preço rápido do Jupiter roda a cada 3 segundos. O “percurso fino” pede cotação a cada 2 segundos (5 segundos se já houver posição).
- `ClienteHTTP` abre uma conexão nova por pedido (`requests.get` sem sessão).
- `MarketSnapshotRecorder` grava snapshot e o próprio código diz que o histórico **não é podado**: cerca de 1.440 linhas por mint por dia, e cerca de 144.000 linhas por dia se observar 100 mints.
- Percursos em JSONL, histórico de preço na posição (até 600 pontos) e o log em arquivo crescem sem teto de memória no processo e sem teto de disco no desenho do snapshot.

Num Droplet de 512 MB a 1 GB, três processos Python mais um dashboard 3D e pedidos a cada 2 segundos competem com o sistema. A versão nova cabe nesse tamanho porque corta esse desenho, não porque “otimiza o modelo”.

## O que a versão nova muda

O motor fica em `spiderbot/engine`. É biblioteca padrão do Python: sem pip, sem Three.js, sem Jupiter no caminho quente, sem SQLite crescendo. O bot antigo continua no repositório para consulta. Não rode os dois juntos.

- **Paper é o único modo que sobe.** `live` encerra o processo com erro. Não há assinatura de transação.
- **Risco.** Tamanho da ordem limitado por percentual do capital, teto em US$, impacto máximo na liquidez, número de posições (1 a 3) e exposição. Saída por stop, alvo, trailing, tempo e queda de liquidez. Drawdown máximo liga a trava, zera as posições de paper e bloqueia entrada nova até o rearme.
- **Estratégia com interface.** `MemecoinMomentum.evaluate(snapshot)` devolve aprovado ou não, com motivo. RugCheck é trava, não bônus. Dado ausente não passa.
- **Backtest.** O sinal sai numa barra e o fill é na barra seguinte, com taxa e slippage. Métricas: taxa de acerto, PnL, drawdown máximo, fator de lucro, expectativa e Sharpe (por barra e anualizado, taxa livre de risco zero).
- **Rede.** Poucas chamadas por ciclo (perfis DexScreener, um lote de pares, no máximo duas consultas RugCheck), pausa entre hosts, retentativa com espera e `Retry-After`, resposta limitada a 1 MB.
- **Painel.** Um HTML de 14.370 bytes, servido pelo próprio processo. Gráfico de preço com marcas de compra e venda, curva de capital, posições, sinais, operações, risco, registros e botões de pausar, trava e backtest. WebSocket empurra o estado a cada 2 segundos **só se alguém está ligado**; senão o processo não monta esse JSON. Senha em `SPIDERBOT_DASHBOARD_PASSWORD`. Sem senha, o painel não abre. `/health` fica aberto para o balanceador.
- **Deploy.** Dockerfile sem pacote pip, Compose com volume e teto de 256 MB, script de Droplet, Caddy opcional, e um spec de App Platform como alternativa.

### Backtest da amostra sintética

Comando: `python3 -m engine backtest`, a partir de `spiderbot/`, capital inicial 100 US$, regras padrão. A série é inventada (um token que sobe até o alvo, outro que cai até o stop). Não é histórico de mercado.

| Métrica | Valor medido |
|---|---|
| Operações fechadas | 2 |
| Vitórias / derrotas | 1 / 1 |
| Taxa de acerto | 50% |
| PnL líquido | 0,627457 US$ |
| Capital final | 100,627457 US$ |
| Retorno | 0,6275% |
| Drawdown máximo | 0,4906% |
| Fator de lucro | 1,5246 |
| Expectativa por operação | 0,313729 US$ |
| Sharpe por barra | 0,3045 |
| Sharpe anualizado | 98,7711 |
| Espaço entre barras | 300 s |

O Sharpe anualizado é `0,3045 * sqrt(365,25 * 24 * 3600 / 300)`. Em meia dúzia de barras isso explode e **não estima** o que o bot faria na Solana. Taxa e slippage entram na conta. O painel repete esse aviso.

Num teste local com a DexScreener de verdade (não é o backtest), o paper abriu duas posições pequenas. Na tela, naquele instante, o saldo estava em 90,00 US$, o capital marcado em 99,44 US$ e o PnL em −0,56 US$ (−0,56%), drawdown 0,56%. Isso é slippage e movimento de preço de poucos minutos, não um resultado de estratégia.

### Memória e CPU medidos

Docker não está instalado aqui, então o tamanho da imagem **não foi medido**. A imagem só adiciona o código do motor em cima de `python:3.12-slim`, sem `pip install`.

| Medida | Valor |
|---|---|
| `ru_maxrss` ao importar `engine` | 20.060 KB |
| RSS do processo servindo o painel | 29.216 kB |
| Pico `VmHWM` | 29.216 kB |
| Threads | 2 |
| CPU (`ps`, 35 s depois de subir) | 0,3% |
| Varredura ao vivo no processo | 6 tokens, 3 HTTP ok, 0 erro |
| Varredura avulsa | 4 tokens, 2 HTTP ok, 0 erro, 0,6 s |

As duas varreduras reais recusaram a maioria dos tokens (liquidez ausente ou alta demais em 1 hora). O processo não subiu de memória entre a largada e dezenas de segundos depois.

## O que ainda não é promessa

Paper com preço público não é execução. Memecoin perde liquidez em segundos. A DexScreener e o RugCheck falham, atrasam e mudam de formato. O Sharpe da amostra não deve ser usado para decidir dinheiro. Ir ao vivo continua fora deste código, de propósito.
