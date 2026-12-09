# SpiderBot

Simulação de memecoins na Solana. O motor novo (`python -m engine`) varre a DexScreener, pontua o token, dimensiona a ordem e acompanha stop, alvo e drawdown. **Por padrão é paper: não envia transação e não lê chave de carteira.**

Isto não é recomendação de investimento. Memecoin pode ir a zero. Resultado passado, inclusive o backtest desta pasta, não estima ganho futuro.

O bot antigo continua em `bot.py` (dashboard grande, Jupiter, laboratório). Não rode os dois no mesmo Droplet: o antigo é justamente o que pesa. A análise está em [`docs/ANALYSIS.md`](../docs/ANALYSIS.md).

## O que você precisa

- Python 3.11 ou mais novo. O motor novo **não instala pacote pip**.
- Para o Droplet: Docker e a conta da DigitalOcean que você já tem.

## Rodar o painel nesta máquina

Na pasta `spiderbot`:

```bash
cd spiderbot
export SPIDERBOT_DASHBOARD_PASSWORD='uma-senha-longa'
python3 -m engine
```

Abra [http://127.0.0.1:8080](http://127.0.0.1:8080). A saúde (sem senha) é [http://127.0.0.1:8080/health](http://127.0.0.1:8080/health).

O processo escuta só em `127.0.0.1`. Para ver do iPhone na mesma rede, use um túnel ou, se aceitar o risco da rede local:

```bash
export SPIDERBOT_HOST=0.0.0.0
export SPIDERBOT_DASHBOARD_PASSWORD='uma-senha-longa'
python3 -m engine
```

Sem a senha, o painel não abre fora de localhost e, mesmo em localhost, a API do painel responde 503 até a variável existir. O estado fica em `.runtime/` (saldo, posições, curva). Não commite essa pasta.

No painel, em português: preço com marcas de compra e venda, curva de capital, posições, sinais, operações, drawdown, trava de emergência, pausa e backtest da amostra. O gráfico chega por WebSocket. Se o celular perder o socket, a página passa a consultar a cada 5 segundos, não em loop apertado.

## Configuração

A senha **só** vem do ambiente, nunca de arquivo:

| Variável | Padrão | Para quê |
|---|---|---|
| `SPIDERBOT_DASHBOARD_PASSWORD` | vazio | Senha do painel. Obrigatória se o host não for localhost. |
| `SPIDERBOT_MODE` | `paper` | Qualquer outro valor impede a subida. |
| `SPIDERBOT_LIVE_TRADING` | `false` | `true` impede a subida. |
| `SPIDERBOT_HOST` | `127.0.0.1` | `0.0.0.0` no Docker. |
| `SPIDERBOT_PORT` | `8080` | Porta HTTP. |
| `SPIDERBOT_DATA_DIR` | `.runtime` | Estado. No Docker, `/data`. |
| `SPIDERBOT_INITIAL_CASH` | `100` | Capital paper inicial, em US$. |
| `SPIDERBOT_SCAN_INTERVAL` | `45` | Segundos entre varreduras. Mínimo 15. |
| `SPIDERBOT_MAX_POSITION_USD` | `5` | Teto de cada ordem. |
| `SPIDERBOT_MAX_POSITIONS` | `2` | Posições abertas, de 1 a 3. |
| `SPIDERBOT_MAX_DRAWDOWN_PCT` | `20` | Trava e fecha o paper se o capital cair isso a partir do pico. |
| `SPIDERBOT_STOP_LOSS_PCT` | `12` | Stop, em % abaixo do preço de entrada. |
| `SPIDERBOT_TAKE_PROFIT_PCT` | `35` | Alvo. |
| `SPIDERBOT_COOKIE_SECURE` | `0` | Use `1` atrás de HTTPS. |
| `SPIDERBOT_CONFIG` | vazio | JSON opcional. Não coloque senha nele. |
| `SPIDERBOT_SELL_TEST` | `true` | Cotação de venda no Jupiter antes da compra paper. Sem rota ou impacto alto: não compra. |
| `SPIDERBOT_SELL_TEST_USD` | `1` | Valor em US$ da quantidade cotada. |
| `SPIDERBOT_SELL_TEST_MAX_IMPACT_PCT` | `15` | Impacto máximo aceite na cotação de venda. |
| `SPIDERBOT_SELL_TEST_TIMEOUT` | `4` | Timeout curto da cotação, em segundos. |
| `SPIDERBOT_JUPITER_MIN_INTERVAL` | `2.1` | Pausa entre cotações. Mínimo 2 s. |
| `SPIDERBOT_MIN_LP_LOCKED_PCT` | `80` | `lpLockedPct` mínimo do RugCheck. `0` desliga. |
| `SPIDERBOT_MAX_INSIDERS` | `0` | `graphInsidersDetected` acima disto é KILL. |
| `SPIDERBOT_RUGCHECK_MAX_BYTES` | `300000` | Aborta o relatório completo acima disto. Máximo 300000. |
| `SPIDERBOT_RUGCHECK_TIMEOUT` | `4` | Timeout do RugCheck profundo, em segundos. |
| `SPIDERBOT_TOURNAMENT_CASH` | `100` | Capital paper de cada estratégia. |
| `SPIDERBOT_TOURNAMENT_DAYS` | `6` | Duração do torneio. No fim congela e declara o vencedor. |
| `SPIDERBOT_TUNE_HOURS` | `6` | De quanto em quanto tempo cada livro afina os próprios limites. |
| `SPIDERBOT_GOPLUS` | `true` | Checagem extra GoPlus (mint, freeze, taxa, não transferível), com cache. |
| `SPIDERBOT_PUMP_FEED` | `true` | Websocket público da pump.fun; se cair, passa a polling. |
| `SPIDERBOT_SMART_WALLETS` | vazio | Carteiras extra, separadas por vírgula. |
| `HELIUS_API_KEY` | vazio | Sem chave, a estratégia Smart não copia ninguém. |

O exemplo versionado é `engine/config.example.json`. Copie se quiser ajustar filtro e risco:

```bash
cp engine/config.example.json engine/config.json
export SPIDERBOT_CONFIG="$PWD/engine/config.json"
```

`config.json` local não deve ir para o Git.

## Telegram

Os avisos são opcionais e usam só a biblioteca padrão (`urllib`). Se `TELEGRAM_BOT_TOKEN` ou `TELEGRAM_CHAT_ID` estiver vazio, nada é enviado e o log registra uma vez que o Telegram está desligado. Uma falha da API não para o paper.

| Variável | Padrão | Para quê |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | vazio | Token do bot. Só no ambiente, nunca no Git. |
| `TELEGRAM_CHAT_ID` | vazio | Conversa que recebe as mensagens. |
| `TELEGRAM_SUMMARY_INTERVAL_MINUTES` | `60` | Resumo periódico. `0` desliga só o resumo. |
| `TELEGRAM_TRADE_ALERTS` | `true` | Uma mensagem curta em cada compra e venda paper. |

Como criar o bot:

1. No Telegram, abra `@BotFather`, envie `/newbot` e siga as perguntas. Ele devolve um token no formato `123456:ABC...`. Guarde esse token só no `.env` ou nas variáveis do Droplet.
2. Abra o seu bot e toque em **Iniciar** (ou envie `/start`). Sem isso ele não pode falar com você.
3. No navegador, abra `https://api.telegram.org/botSEU_TOKEN/getUpdates` (troque `SEU_TOKEN`). No JSON, o número em `message.chat.id` é o `TELEGRAM_CHAT_ID`. Não compartilhe essa página: a URL contém o token.
4. No `.env` do Droplet (o Compose já lê esse arquivo):

```text
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=123456789
TELEGRAM_SUMMARY_INTERVAL_MINUTES=60
TELEGRAM_TRADE_ALERTS=true
```

O que chega no celular, em HTML, no fuso de Lisboa: aviso ao iniciar ou reiniciar, um aviso curto de compra ou venda (emoji, símbolo, preço, tamanho ou resultado e o motivo: alvo, stop, trailing ou manual) e um resumo compacto de hora em hora. O resumo mostra capital, variação total, resultado da hora, operações e posições em colunas, queda máxima e se a trava está ok. Sem operação ou sem posição, ele diz isso em vez de deixar a lista vazia. Se o processo cair com erro, ele tenta avisar antes de sair.

## Backtest

Sem rede, com a amostra sintética (dois tokens inventados):

```bash
cd spiderbot
python3 -m engine backtest
```

Nesta máquina, essa amostra fechou 2 operações, taxa de acerto 50%, PnL líquido 0,627457 US$ sobre 100 US$, drawdown máximo 0,4906% e Sharpe anualizado 98,7711. O Sharpe alto é artefato de uma série de poucos minutos (barras de 300 s). Não use esse número para operar. O detalhe está na análise.

CSV, se você tiver barras exportadas (colunas obrigatórias `timestamp`, `mint`, `price_usd`; as demais estão no exemplo de config e no código de `engine/backtest.py`):

```bash
python3 -m engine backtest --csv caminho.csv
```

O botão **Rodar backtest** no painel usa a mesma amostra sintética, não o seu CSV.

## Paper

`python3 -m engine` já é paper. Ele compra e vende só na simulação, com taxa e slippage, usando preço público da DexScreener. Pausar para a varredura e deixa o risco cuidar de posição aberta. A trava de emergência fecha as posições de paper e bloqueia entrada nova até **Rearmar**.

Não há confirmação clique a clique como no bot antigo: o teto por ordem, o número de posições, o impacto na liquidez e a trava de drawdown substituem isso. O capital padrão por ordem é no máximo 5 US$.

## Ir ao vivo

Não vá. Este processo recusa `SPIDERBOT_MODE=live` e `SPIDERBOT_LIVE_TRADING=true` e termina com código 2. Não há adaptador de carteira, não há assinatura e não há envio de transação. Um modo real, se um dia existir, teria de ser outro componente, revisado, e nunca o padrão.

## Testes

```bash
python3 -m unittest discover -s spiderbot -p "teste_engine*.py" -v
```

São 28 testes, sem rede: risco, estratégia, backtest, HTTP com retentativa, painel com senha e `/health` aberto. Os `teste_*.py` antigos cobrem o `bot.py` e pedem `requests`.

## DigitalOcean — o que eu recomendo

Use um **Droplet Basic de 512 MiB (1 vCPU, US$ 4/mês)**. É mais barato que o menor container do App Platform (512 MiB, US$ 5/mês em `apps-s-1vcpu-0.5gb`) e o disco do Droplet guarda o estado. No App Platform o disco some quando o app é recriado, então saldo e operações de paper se perdem.

O processo medido ficou em cerca de 29 MB de RAM e bem abaixo de 1% de CPU fora da varredura. Cabe em 512 MiB **se o bot antigo estiver desligado**. O script cria 1 GB de swap quando a máquina tem menos de 1 GB de RAM. Se você for colocar Caddy e outras coisas no mesmo Droplet, o de 1 GiB (US$ 6/mês) sobra mais folga. Não deixe o MemeBot antigo rodando junto.

Preços conferidos na tabela pública da DigitalOcean (Droplets Basic e App Platform, planos vigentes). Confira na hora de criar, porque a tabela muda.

### Conta, Droplet e variáveis

1. Entre na conta DigitalOcean que você já tem.
2. Crie um Droplet **Ubuntu**, plano Basic **512 MiB / 1 vCPU**. Anote o IP.
3. No painel da DigitalOcean, um Cloud Firewall é o caminho simples: libere SSH (22) e TCP 8080. Se for usar HTTPS, libere 80 e 443 e **não** deixe 8080 aberto para a internet.
4. No seu computador: `ssh root@SEU_IP`
5. Instale o Git se precisar e clone este repositório, por exemplo em `/opt/spiderbot`.
6. Copie o ambiente e **troque a senha**:

```bash
cd /opt/spiderbot
cp env.example .env
chmod 600 .env
nano .env
```

No `.env` do Droplet:

- `SPIDERBOT_DASHBOARD_PASSWORD` — senha longa, a que você digita no iPhone.
- `SPIDERBOT_MODE=paper`
- `SPIDERBOT_LIVE_TRADING=false`
- `SPIDERBOT_HOST=0.0.0.0` (o Compose já força isso)
- `SPIDERBOT_DATA_DIR=/data`
- `SPIDERBOT_PUBLISH=8080` enquanto não houver domínio.

7. Suba:

```bash
sudo bash deploy/setup-droplet.sh
```

O script instala Docker, liga o serviço no boot, cria swap se a RAM for baixa, desliga os units antigos `memebot`, `memebot-publico` e `memebot-sombra` se existirem, e faz `docker compose up -d --build`. O container reinicia sozinho (`unless-stopped`) e o volume `spiderbot-data` guarda `/data`.

8. No iPhone: `http://SEU_IP:8080`, entre com a senha. Confira `http://SEU_IP:8080/health`.

HTTP com senha atravessa a rede sem cifrar. Para o dia a dia no celular, use HTTPS.

### HTTPS com Caddy (opcional)

Aponte um domínio para o IP do Droplet. No `.env`:

```text
SPIDERBOT_DOMAIN=bot.seudominio.com
SPIDERBOT_PUBLISH=127.0.0.1:8080
SPIDERBOT_COOKIE_SECURE=1
```

Feche a porta 8080 no firewall e deixe 80 e 443. Depois:

```bash
docker compose --profile https up -d
```

O Caddy pede o certificado sozinho. O painel fica em `https://bot.seudominio.com`.

### App Platform, se você não quiser cuidar do Droplet

O arquivo `.do/app.yaml` descreve um serviço Dockerfile, health em `/health`, instância `apps-s-1vcpu-0.5gb` e a senha como secret. Dá para criar o app pelo painel (Apps → Create → GitHub → este repositório, branch `main`) apontando esse spec, ou importar o YAML. Defina `SPIDERBOT_DASHBOARD_PASSWORD` como secret na hora.

Use isso só se aceitar perder o estado a cada deploy. Para um bot ligado o dia inteiro, o Droplet de 512 MiB é a opção mais barata e mais simples.

## Aviso

Simulação com preço de API não é ordem executada. Slippage real, taxa de rede e rug podem ser piores do que o modelo. Não coloque senha, chave ou seed no Git. Não exponha o painel sem senha.
