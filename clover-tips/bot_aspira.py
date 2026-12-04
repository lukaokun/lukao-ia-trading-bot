# -*- coding: utf-8 -*-
"""
CLOVER TIPS (by Aspira) — bot de entrada no grupo de apostas desportivas
-------------------------------------------------------------
Fala em privado com cada pessoa, confirma os 18 anos, leva-a a depositar
na casa de apostas parceira pelo link de afiliado e, depois de um admin
aprovar o print do depósito, entrega links pessoais (uso único) para os grupos.

Requisitos:  Python 3.8+  e  pip install requests
"""

import html
import json
import logging
import os
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests

# ═══════════════════════════════════════════════════════════════
#  CONFIGURAÇÃO — só precisas de mexer aqui
# ═══════════════════════════════════════════════════════════════
BOT_TOKEN      = "COLOQUE_AQUI"   # dado pelo @BotFather (nunca o partilhes num chat)
CHANNEL_ID     = "COLOQUE_AQUI"   # grupo das tips (-100...)  -> escreve /id no grupo
VIP_GROUP_ID   = "COLOQUE_AQUI"              # grupo VIP (-100...) -> fica "" porque só há o grupo das tips
ADMIN_GROUP_ID = "COLOQUE_AQUI"   # grupo dos admins    (-100...)  -> onde chegam os prints
AFFILIATE_LINK = "COLOQUE_AQUI"   # link de afiliado da casa de apostas (https://...)
LINK_REGISTO   = "COLOQUE_AQUI"              # link para criar conta (deixa "" para usar o AFFILIATE_LINK)

NOME_CANAL      = "CLOVER TIPS"          # nome da marca nas mensagens
NOME_INFLUENCER = "Aspira"               # quem «fala» em privado
NOME_CASA       = "DBBET"          # casa de apostas parceira (ex.: "Betano")

DEPOSITO_MINIMO      = 30                # €
DEPOSITO_ACONSELHADO = 50                # €

SORTEIO_ATIVO  = True                    # False = sem sorteio, só acesso gratuito
VAGAS_SORTEIO  = 10                      # vagas reais (conta quem foi aprovado)
VALOR_SORTEIO  = "500€"

SEGUNDOS_ATE_PEDIR_PRINT    = 4          # espera entre o botão DEPOSITAR e o pedido do print
LINK_VALIDADE_MINUTOS       = 60         # validade de cada link pessoal
LEMBRETES_HORAS             = [2, 24, 72]
LEMBRETES_SO_ENTRE          = (10, 22)   # só envia lembretes entre estas horas
SEGUNDOS_A_ESCREVER_PRIVADO = 1.2        # «a escrever…» antes de cada mensagem
SEGUNDOS_PAUSA_DEPOIS_MSG2  = 3          # pausa entre a mensagem 2 (Boas…) e a 3 (oferta)

PREFIXO_FICHEIROS = "aspira"             # aspira_utilizadores.json, aspira_estado.json, aspira.log
# ═══════════════════════════════════════════════════════════════

PASTA     = os.path.dirname(os.path.abspath(__file__))
F_UTIL    = os.path.join(PASTA, f"{PREFIXO_FICHEIROS}_utilizadores.json")
F_ESTADO  = os.path.join(PASTA, f"{PREFIXO_FICHEIROS}_estado.json")
F_LOG     = os.path.join(PASTA, f"{PREFIXO_FICHEIROS}.log")
API       = f"https://api.telegram.org/bot{BOT_TOKEN}/"
MAX_LOG   = 5 * 1024 * 1024
FASES_COM_LEMBRETE = ("novo", "18ok", "a_registar", "a_enviar", "rejeitado")


def _para_id(valor):
    try:
        return int(str(valor).strip())
    except (TypeError, ValueError):
        return None


CHANNEL = _para_id(CHANNEL_ID)
VIP     = _para_id(VIP_GROUP_ID)
ADMIN   = _para_id(ADMIN_GROUP_ID)
CONFIG_OK = bool(
    CHANNEL and ADMIN
    and AFFILIATE_LINK.startswith("http")
    and NOME_CASA and NOME_CASA != "COLOCA_AQUI"
    and (VIP or str(VIP_GROUP_ID).strip() == "")
)

# ───────────────────────── LOG ─────────────────────────
class LogLimitado(logging.FileHandler):
    """Escreve no ficheiro e apaga-o quando passa de 5 MB."""
    def emit(self, record):
        try:
            if self.stream and self.stream.tell() > MAX_LOG:
                self.stream.seek(0)
                self.stream.truncate()
        except Exception:
            pass
        super().emit(record)


def limpo(texto):
    """Nunca deixa o token aparecer no log."""
    return str(texto).replace(BOT_TOKEN, "***") if BOT_TOKEN else str(texto)


log = logging.getLogger("aspira")
log.setLevel(logging.INFO)
_fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
_fh = LogLimitado(F_LOG, encoding="utf-8")
_fh.setFormatter(_fmt)
_ch = logging.StreamHandler(sys.stdout)
_ch.setFormatter(_fmt)
log.addHandler(_fh)
log.addHandler(_ch)

# ───────────────────────── DADOS ─────────────────────────
LOCK = threading.RLock()
_locks_utilizador = defaultdict(threading.RLock)
ULTIMA_MSG = {}


def lock_de(uid):
    with LOCK:
        return _locks_utilizador[int(uid)]


def carregar(caminho, padrao):
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return padrao
    except Exception as e:
        log.error("Não consegui ler %s (%s). A começar vazio e a guardar cópia.", caminho, e)
        try:
            os.replace(caminho, caminho + f".avariado_{int(time.time())}")
        except Exception:
            pass
        return padrao


UTIL = carregar(F_UTIL, {})
ESTADO = carregar(F_ESTADO, {"msgs_tips": []})


def _gravar(caminho, dados):
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, caminho)


def guardar():
    with LOCK:
        _gravar(F_UTIL, UTIL)


def guardar_estado():
    with LOCK:
        _gravar(F_ESTADO, ESTADO)


def utilizador(uid, frm=None):
    """Devolve (e cria, se preciso) o registo da pessoa."""
    with LOCK:
        k = str(uid)
        u = UTIL.get(k)
        if u is None:
            agora = time.time()
            u = UTIL[k] = {
                "nome": "", "username": "", "fase": "novo", "desde": agora,
                "ultima_acao": agora, "lembretes": 0, "conta_id": "",
                "pedido": False, "pedido_vip": False, "sem_lembretes": False,
                "admin_msg": None,
            }
        if frm:
            u["nome"] = frm.get("first_name") or u.get("nome") or "amigo"
            u["username"] = frm.get("username") or ""
        return u


def mudar_fase(u, fase):
    agora = time.time()
    u["fase"] = fase
    u["desde"] = agora
    u["ultima_acao"] = agora
    u["lembretes"] = 0


def vagas_restantes():
    with LOCK:
        aprovados = sum(1 for u in UTIL.values() if u.get("fase") == "aprovado")
    return max(0, VAGAS_SORTEIO - aprovados)


def esc(t):
    return html.escape(str(t or ""))

# ───────────────────────── TELEGRAM ─────────────────────────
def pedido_telegram(metodo, **dados):
    """Faz o pedido à Bot API. Em 429 espera o retry_after e tenta de novo."""
    for _ in range(5):
        try:
            r = requests.post(API + metodo, json=dados,
                              timeout=45 if metodo == "getUpdates" else 20)
            res = r.json()
        except Exception as e:
            log.warning("Falha de rede em %s: %s", metodo, limpo(e))
            time.sleep(3)
            continue
        if res.get("ok"):
            return res
        codigo = res.get("error_code")
        if codigo == 429:
            espera = (res.get("parameters") or {}).get("retry_after", 5)
            log.warning("Limite do Telegram em %s, a esperar %ss", metodo, espera)
            time.sleep(espera + 1)
            continue
        if metodo != "getUpdates" or codigo != 409:
            log.warning("Telegram recusou %s: %s %s", metodo, codigo, res.get("description"))
        return res
    return {"ok": False, "error_code": 0, "description": "sem ligação"}


def enviar(uid, texto, botoes=None, escrever=True):
    """Mensagem privada com «a escrever…». Erro 403 = a pessoa bloqueou o bot."""
    if escrever:
        pedido_telegram("sendChatAction", chat_id=uid, action="typing")
        time.sleep(SEGUNDOS_A_ESCREVER_PRIVADO)
    dados = {"chat_id": uid, "text": texto, "parse_mode": "HTML",
             "disable_web_page_preview": True}
    if botoes:
        dados["reply_markup"] = {"inline_keyboard": botoes}
    res = pedido_telegram("sendMessage", **dados)
    if not res.get("ok") and res.get("error_code") == 403:
        with LOCK:
            u = UTIL.get(str(uid))
            if u and u["fase"] not in ("aprovado", "menor", "bloqueou"):
                u["fase"] = "bloqueou"
                guardar()
                log.info("Utilizador %s bloqueou o bot", uid)
    return res


def responder_grupo(chat_id, texto, reply_to=None):
    dados = {"chat_id": chat_id, "text": texto, "parse_mode": "HTML"}
    if reply_to:
        dados["reply_to_message_id"] = reply_to
        dados["allow_sending_without_reply"] = True
    return pedido_telegram("sendMessage", **dados)


def e_admin(chat_id, msg):
    if (msg.get("sender_chat") or {}).get("id") == chat_id:   # admin anónimo
        return True
    uid = (msg.get("from") or {}).get("id")
    if not uid:
        return False
    r = pedido_telegram("getChatMember", chat_id=chat_id, user_id=uid)
    return r.get("ok") and r["result"].get("status") in ("creator", "administrator")


def tirar_botoes(chat_id, message_id):
    pedido_telegram("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                    reply_markup={"inline_keyboard": []})

# ───────────────────────── BOTÕES ─────────────────────────
BTN_IDADE = [[{"text": "✅ Sim, tenho 18 anos ou mais", "callback_data": "idade_sim"}],
             [{"text": "❌ Não", "callback_data": "idade_nao"}]]
BTN_QUERO = [[{"text": "🔥 QUERO ACESSO", "callback_data": "quero"}]]


def btn_depositar():
    return [[{"text": "💰 DEPOSITAR", "url": AFFILIATE_LINK}]]


def btn_registo():
    return [[{"text": "📝 CRIAR CONTA", "url": LINK_REGISTO or AFFILIATE_LINK}],
            [{"text": "✅ JÁ CRIEI A CONTA", "callback_data": "conta_ok"}]]

# ───────────────────────── TEXTOS ─────────────────────────
AVISO = "\n\n🔞 +18 · Sem garantia de ganhos. Aposta com responsabilidade."
RODAPE_LEMBRETE = "\n\n<i>Não queres receber lembretes? Escreve /parar.</i>"


def grupos_texto():
    return "ao meu grupo de tips e à comunidade VIP" if VIP else "ao meu grupo de tips"


def o_link():
    return "os teus links" if VIP else "o teu link"


def link_novo():
    return "links novos" if VIP else "um link novo"


def t_boas_vindas(nome):          # 1
    return (f"Olá, {esc(nome)}! 👋 Daqui é o <b>{esc(NOME_INFLUENCER)}</b>.\n\n"
            f"Antes de te explicar como entrar no <b>{esc(NOME_CANAL)}</b> ⚽, "
            f"confirma-me só que tens 18 anos ou mais.")


def t_idade_ok(nome):             # 2
    return (f"Boas {esc(nome)}! 🙌 Ainda bem que queres levar as tuas apostas a sério "
            f"e seguir as minhas <b>TIPS</b>! ⚽📈")


def t_oferta():                   # 3 (muda sozinha com as vagas)
    if not SORTEIO_ATIVO:
        return f"Como agradecimento, vou-te dar <b>ACESSO GRATUITO</b> {grupos_texto()}! 🎁" + AVISO
    v = vagas_restantes()
    if v == 0:
        return (f"Como agradecimento, vou-te dar <b>ACESSO GRATUITO</b> {grupos_texto()}! 🎁\n\n"
                f"O sorteio de {esc(VALOR_SORTEIO)} para as primeiras {VAGAS_SORTEIO} pessoas "
                f"já está preenchido, mas o acesso continua gratuito." + AVISO)
    restam = "Já só resta <b>1 vaga</b>" if v == 1 else f"Já só restam <b>{v} vagas</b>"
    return (f"Como agradecimento, vou-te dar <b>ACESSO GRATUITO</b> {grupos_texto()}, "
            f"com um sorteio de <b>{esc(VALOR_SORTEIO)}</b> para as primeiras "
            f"{VAGAS_SORTEIO} pessoas! 🎁\n\n⚠️ {restam}, por isso tens que ser rápido!" + AVISO)


def t_criar_conta():              # 4a
    return (f"📝 Cria a tua conta na <b>{esc(NOME_CASA)}</b>, a nossa casa de "
            f"apostas parceira, no botão abaixo 👇\n\n"
            f"⚠️ Tem de ser por este link, senão não consigo confirmar a tua entrada.\n\n"
            f"Quando tiveres a conta criada, carrega em <b>✅ JÁ CRIEI A CONTA</b>.")


def t_deposito(apos_conta=False): # 4b
    inicio = "Boa! ✅ Conta criada.\n\n💰 P" if apos_conta else "P"
    return (f"{inicio}ara libertares o teu acesso, só tens de fazer um depósito mínimo de "
            f"<b>{DEPOSITO_MINIMO}€</b> na <b>{esc(NOME_CASA)}</b>, a nossa casa de apostas parceira.\n\n"
            f"💡 O recomendado é <b>{DEPOSITO_ACONSELHADO}€</b>, para gerires bem a tua banca.\n"
            f"💰 O dinheiro continua a ser teu: fica na tua conta da {esc(NOME_CASA)}.")


def t_pedir_print():              # 5
    return (f"📸 Depois de depositares, envia-me aqui um print onde se veja:\n"
            f"✅ o depósito feito (valor e data)\n"
            f"✅ o ID da tua conta da {esc(NOME_CASA)}")


T_RECEBI    = ("📥 Recebi, obrigado! A minha equipa já está a verificar. "
               f"Assim que estiver ok mando-te aqui {o_link()} 🔐")                    # 6
T_EM_ANALISE = f"⏳ Já tenho o teu comprovativo em análise. Assim que estiver ok mando-te aqui {o_link()} 🔐"


def t_rejeitado():                # 8
    return (f"😕 Não consegui validar o teu depósito.\n\nVê se o print mostra o depósito "
            f"(mínimo {DEPOSITO_MINIMO}€ e data) e o ID da tua conta. Depois manda-me outro print aqui.")


T_MENOR = f"Obrigado pela sinceridade! 🙏 O {NOME_CANAL} é só para maiores de 18 anos."          # 9
T_START = "Escreve /start para começarmos 🙂"
T_CONFIG = "⚙️ O bot ainda está a ser configurado. Volta daqui a pouco!"


def t_ajuda():
    return ("📋 <b>Comandos</b>\n\n"
            f"/start — começar a entrada (ou receber {link_novo()}, se já foste aprovado)\n"
            "/banca 50 — calcular a gestão de banca para 50€\n"
            "/parar — deixar de receber lembretes\n"
            "/ajuda — ver esta lista")


def texto_lembrete(fase, n, nome):
    if fase in ("novo", "18ok"):
        textos = [
            f"👋 {esc(nome)}, o teu <b>ACESSO GRATUITO</b> {grupos_texto()} do {esc(NOME_CANAL)} continua à tua espera! ⚽",
            f"⚽ As tips continuam a sair todos os dias no {esc(NOME_CANAL)}. Ainda vais a tempo de entrar!",
            "⏰ Último lembrete: o teu acesso ainda está disponível. Lembra-te: deposita só o que podes perder. 🔞",
        ]
        return textos[min(n, 2)] + RODAPE_LEMBRETE, BTN_QUERO
    if fase == "a_registar":
        return (f"📝 {esc(nome)}, só falta criares a tua conta na {esc(NOME_CASA)} para "
                f"avançarmos com o teu acesso!" + RODAPE_LEMBRETE), btn_registo()
    if fase == "a_enviar":
        return (f"📸 {esc(nome)}, falta só o print com o depósito e o ID da tua conta da "
                f"{esc(NOME_CASA)} para libertares o teu acesso!" + RODAPE_LEMBRETE), btn_depositar()
    if fase == "rejeitado":
        return ("😕 Ainda não consegui validar o teu depósito. Manda-me outro print com o valor, "
                "a data e o ID da conta." + RODAPE_LEMBRETE), btn_depositar()
    return None, None

# ───────────────────────── PASSOS DA ENTRADA ─────────────────────────
def pedir_idade(uid, u):
    mudar_fase(u, "novo")
    guardar()
    enviar(uid, t_boas_vindas(u["nome"]), BTN_IDADE)


def mostrar_registo(uid, u):
    mudar_fase(u, "a_registar")
    guardar()
    enviar(uid, t_criar_conta(), btn_registo())


def mostrar_deposito(uid, u, apos_conta=False):
    if u["fase"] != "rejeitado":
        mudar_fase(u, "a_enviar")
    else:
        u["ultima_acao"] = time.time()
    guardar()
    enviar(uid, t_deposito(apos_conta), btn_depositar())
    # O Telegram não avisa quando alguém abre um botão de link: o pedido do print sai por tempo.
    threading.Timer(SEGUNDOS_ATE_PEDIR_PRINT, pedir_print, args=(uid,)).start()


def pedir_print(uid):
    try:
        with lock_de(uid):
            u = UTIL.get(str(uid))
            if u and u["fase"] in ("a_enviar", "rejeitado"):
                enviar(uid, t_pedir_print())
    except Exception:
        log.exception("Erro a pedir o print a %s", uid)


def enviar_links(uid, u, reenvio=False):
    grupos = [("⚽ ENTRAR NO GRUPO", CHANNEL, "pedido")]
    if VIP:
        grupos.append(("💎 COMUNIDADE VIP", VIP, "pedido_vip"))
    botoes, aceites = [], []
    expira = int(time.time()) + LINK_VALIDADE_MINUTOS * 60
    for nome_grupo, gid, chave in grupos:
        if u.get(chave):
            u[chave] = False
            r = pedido_telegram("approveChatJoinRequest", chat_id=gid, user_id=uid)
            if r.get("ok"):
                aceites.append(nome_grupo)
                continue
        r = pedido_telegram("createChatInviteLink", chat_id=gid,
                            name=f"{PREFIXO_FICHEIROS}-{uid}"[:32],
                            member_limit=1, expire_date=expira)
        if r.get("ok"):
            botoes.append([{"text": nome_grupo, "url": r["result"]["invite_link"]}])
        else:
            log.error("Não consegui criar link para %s no grupo %s", uid, gid)
    guardar()

    if not botoes and not aceites:
        enviar(uid, f"⚠️ Tive um problema a criar {o_link()}. A equipa já foi avisada e "
                    "resolve isto em breve. Podes tentar outra vez com /start daqui a pouco.")
        responder_grupo(ADMIN, f"⚠️ Não consegui criar links para <code>{uid}</code>. "
                               f"Confirma que o bot é admin com permissão para convidar utilizadores.")
        return

    if reenvio:
        texto = f"🔐 Aqui tens o teu acesso ao <b>{esc(NOME_CANAL)}</b>."
    else:
        texto = f"🎉 Depósito confirmado! Bem-vindo à comunidade do <b>{esc(NOME_CANAL)}</b>! ⚽"
    if botoes:
        if len(botoes) > 1:
            texto += (f"\n\nOs links são só teus, funcionam uma vez e valem "
                      f"{LINK_VALIDADE_MINUTOS} minutos.")
        else:
            texto += (f"\n\nO link é só teu, funciona uma vez e vale "
                      f"{LINK_VALIDADE_MINUTOS} minutos. 👇")
    if aceites:
        if VIP:
            texto += "\n\n✅ Já te aceitei em: " + ", ".join(aceites)
        else:
            texto += "\n\n✅ Já te aceitei no grupo! Vais vê-lo na tua lista de conversas do Telegram."
    if botoes:
        texto += (f"\n\nSe {'os links expirarem' if len(botoes) > 1 else 'o link expirar'}, "
                  f"escreve /start e mando-te {link_novo()}.")
    texto += AVISO
    enviar(uid, texto, botoes or None)


def enviar_para_admins(uid, u, m):
    legenda_pessoa = (m.get("caption") or "").strip()
    if legenda_pessoa and len(legenda_pessoa) <= 40:
        u["conta_id"] = legenda_pessoa
    legenda = (f"🧾 Novo comprovativo — {NOME_CANAL}\n\n"
               f"👤 {u['nome']}\n"
               f"🔗 @{u['username'] or '—'}\n"
               f"🆔 Telegram: {uid}\n"
               f"🎰 ID da conta {NOME_CASA}: {u.get('conta_id') or 'não indicado'}\n"
               f"💶 Depósito mínimo: {DEPOSITO_MINIMO}€")
    if legenda_pessoa and len(legenda_pessoa) > 40:
        legenda += f"\n💬 Legenda: {legenda_pessoa[:300]}"
    botoes = {"inline_keyboard": [[{"text": "✅ Aprovar", "callback_data": f"apr:{uid}"},
                                   {"text": "❌ Rejeitar", "callback_data": f"rej:{uid}"}]]}
    if m.get("photo"):
        r = pedido_telegram("sendPhoto", chat_id=ADMIN, photo=m["photo"][-1]["file_id"],
                            caption=legenda, reply_markup=botoes)
    else:
        r = pedido_telegram("sendDocument", chat_id=ADMIN, document=m["document"]["file_id"],
                            caption=legenda, reply_markup=botoes)
    if r.get("ok"):
        u["admin_msg"] = r["result"]["message_id"]
        return True
    return False

# ───────────────────────── PRIVADO ─────────────────────────
def comando(texto):
    if not texto.startswith("/"):
        return ""
    return texto.split()[0].split("@")[0].lower()


def cmd_start(uid, frm):
    u = utilizador(uid, frm)
    u["sem_lembretes"] = False
    fase = u["fase"]
    if fase == "menor":
        guardar()
        enviar(uid, T_MENOR)
    elif fase == "aprovado":
        guardar()
        enviar_links(uid, u, reenvio=True)
    elif fase == "pendente":
        guardar()
        enviar(uid, T_EM_ANALISE)
    elif fase == "a_registar":
        mostrar_registo(uid, u)
    elif fase in ("a_enviar", "rejeitado"):
        mostrar_deposito(uid, u)
    else:                                   # novo, 18ok, bloqueou
        pedir_idade(uid, u)


def cmd_banca(uid, texto):
    partes = texto.split(maxsplit=1)
    try:
        banca = float(partes[1].replace("€", "").replace(",", ".").strip())
        if banca <= 0:
            raise ValueError
    except (IndexError, ValueError):
        enviar(uid, "Escreve o valor da tua banca a seguir ao comando. Exemplo: <code>/banca 50</code>")
        return
    f = lambda x: f"{x:.2f}".replace(".", ",") + "€"
    enviar(uid, (f"📊 <b>Gestão de banca para {f(banca)}</b>\n\n"
                 f"• 1 unidade (2%): <b>{f(banca * 0.02)}</b>\n"
                 f"• Máximo numa só aposta (5%): <b>{f(banca * 0.05)}</b>\n"
                 f"• Stop diário (20%): se perderes <b>{f(banca * 0.20)}</b> num dia, paras.\n\n"
                 f"Segue sempre a unidade indicada em cada tip e nunca tentes recuperar perdas "
                 f"a subir o valor." + AVISO))


def tratar_privado(m):
    frm = m["from"]
    uid = frm["id"]
    agora = time.time()
    anterior = ULTIMA_MSG.get(uid, 0)
    ULTIMA_MSG[uid] = agora
    if agora - anterior < 1.5:              # trava abusos
        return

    texto = (m.get("text") or "").strip()
    cmd = comando(texto)

    if not CONFIG_OK:
        enviar(uid, T_CONFIG, escrever=False)
        return

    if cmd == "/start":
        cmd_start(uid, frm)
        return
    if cmd == "/parar":
        u = utilizador(uid, frm)
        u["sem_lembretes"] = True
        guardar()
        enviar(uid, "🔕 Pronto, não te envio mais lembretes. Se mudares de ideias escreve /start.")
        return
    if cmd == "/ajuda":
        enviar(uid, t_ajuda())
        return
    if cmd == "/banca":
        cmd_banca(uid, texto)
        return
    if cmd:
        enviar(uid, t_ajuda())
        return

    u = UTIL.get(str(uid))
    doc = m.get("document") or {}
    e_imagem = bool(m.get("photo")) or str(doc.get("mime_type", "")).startswith("image/")

    if e_imagem:
        if not u or u["fase"] == "novo":
            enviar(uid, T_START)
        elif u["fase"] == "menor":
            enviar(uid, T_MENOR)
        elif u["fase"] == "aprovado":
            enviar(uid, f"✅ O teu acesso já está aprovado! Se precisares de {link_novo()} escreve /start.")
        elif u["fase"] == "pendente":
            enviar(uid, T_EM_ANALISE)
        else:                               # 18ok, a_registar, a_enviar, rejeitado, bloqueou
            utilizador(uid, frm)
            if enviar_para_admins(uid, u, m):
                mudar_fase(u, "pendente")
                guardar()
                log.info("Comprovativo de %s enviado para os admins", uid)
                enviar(uid, T_RECEBI)
            else:
                guardar()
                enviar(uid, "⚠️ Não consegui receber o teu print. Tenta enviar outra vez daqui a pouco.")
        return

    if not texto:
        if not u or u["fase"] == "novo":
            enviar(uid, T_START)
        return

    # Texto curto com números depois de QUERO ACESSO = ID da conta na casa de apostas
    if (u and u["fase"] in ("a_registar", "a_enviar", "pendente", "rejeitado")
            and len(texto) <= 40 and any(c.isdigit() for c in texto)):
        u["conta_id"] = texto
        guardar()
        if u["fase"] == "a_registar":       # mandou o ID = já criou a conta
            enviar(uid, "Anotei o ID da tua conta ✅")
            mostrar_deposito(uid, u, apos_conta=True)
        elif u["fase"] == "pendente":
            responder_grupo(ADMIN, f"🆔 {esc(u['nome'])} (<code>{uid}</code>) enviou o ID da conta: "
                                   f"<code>{esc(texto)}</code>", reply_to=u.get("admin_msg"))
            enviar(uid, "Anotei o ID da tua conta ✅ Já passei à equipa.")
        else:
            enviar(uid, "Anotei o ID da tua conta ✅ Agora só falta o print do depósito 📸")
        return

    if not u or u["fase"] in ("novo", "bloqueou"):
        enviar(uid, T_START)
    elif u["fase"] == "18ok":
        enviar(uid, t_oferta(), BTN_QUERO)
    elif u["fase"] == "a_registar":
        enviar(uid, t_criar_conta(), btn_registo())
    elif u["fase"] in ("a_enviar", "rejeitado"):
        enviar(uid, t_pedir_print(), btn_depositar())
    elif u["fase"] == "pendente":
        enviar(uid, T_EM_ANALISE)
    elif u["fase"] == "aprovado":
        enviar(uid, f"✅ Já tens acesso! Se precisares de {link_novo()} escreve /start.")
    elif u["fase"] == "menor":
        enviar(uid, T_MENOR)

# ───────────────────────── BOTÕES (callbacks) ─────────────────────────
def tratar_callback(q):
    data = q.get("data", "")
    frm = q["from"]
    uid = frm["id"]
    msg = q.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")

    if data.startswith(("apr:", "rej:")):
        decisao_admin(q, data, chat_id, msg)
        return

    pedido_telegram("answerCallbackQuery", callback_query_id=q["id"])
    if not CONFIG_OK or (msg.get("chat") or {}).get("type") != "private":
        return

    u = utilizador(uid, frm)
    fase = u["fase"]

    if data == "idade_sim":
        if fase not in ("novo", "bloqueou"):
            return
        if msg.get("message_id"):
            tirar_botoes(chat_id, msg["message_id"])
        mudar_fase(u, "18ok")
        guardar()
        enviar(uid, t_idade_ok(u["nome"]))
        # Pausa depois da mensagem 2, com «a escrever…» visível durante a pausa
        pedido_telegram("sendChatAction", chat_id=uid, action="typing")
        time.sleep(SEGUNDOS_PAUSA_DEPOIS_MSG2)
        enviar(uid, t_oferta(), BTN_QUERO, escrever=False)

    elif data == "idade_nao":
        if fase not in ("novo", "bloqueou"):
            return
        if msg.get("message_id"):
            tirar_botoes(chat_id, msg["message_id"])
        mudar_fase(u, "menor")
        for chave, gid in (("pedido", CHANNEL), ("pedido_vip", VIP)):
            if u.get(chave) and gid:
                pedido_telegram("declineChatJoinRequest", chat_id=gid, user_id=uid)
                u[chave] = False
        guardar()
        enviar(uid, T_MENOR)

    elif data in ("quero", "conta_ok"):
        if fase in ("18ok", "a_registar") and data == "quero":
            mostrar_registo(uid, u)
        elif fase == "a_registar":          # carregou em JÁ CRIEI A CONTA
            if msg.get("message_id"):       # tira o «JÁ CRIEI», deixa o CRIAR CONTA
                pedido_telegram("editMessageReplyMarkup", chat_id=chat_id,
                                message_id=msg["message_id"],
                                reply_markup={"inline_keyboard": [btn_registo()[0]]})
            mostrar_deposito(uid, u, apos_conta=True)
        elif fase == "18ok":
            mostrar_registo(uid, u)
        elif fase in ("a_enviar", "rejeitado"):
            mostrar_deposito(uid, u)
        elif fase in ("novo", "bloqueou"):
            pedir_idade(uid, u)
        elif fase == "pendente":
            enviar(uid, T_EM_ANALISE)
        elif fase == "aprovado":
            enviar_links(uid, u, reenvio=True)
        elif fase == "menor":
            enviar(uid, T_MENOR)


def decisao_admin(q, data, chat_id, msg):
    if chat_id != ADMIN:
        pedido_telegram("answerCallbackQuery", callback_query_id=q["id"],
                        text="Só funciona no grupo dos admins.", show_alert=True)
        return
    acao, alvo = data.split(":", 1)
    alvo = int(alvo)
    admin_nome = q["from"].get("first_name") or "admin"

    with lock_de(alvo):
        u = UTIL.get(str(alvo))
        if not u or u["fase"] != "pendente" or u.get("admin_msg") != msg.get("message_id"):
            pedido_telegram("answerCallbackQuery", callback_query_id=q["id"],
                            text="Este comprovativo já foi tratado.", show_alert=True)
            tirar_botoes(chat_id, msg.get("message_id"))
            return

        aprovado = acao == "apr"
        marca = f"✅ Aprovado por {admin_nome}" if aprovado else f"❌ Rejeitado por {admin_nome}"
        mudar_fase(u, "aprovado" if aprovado else "rejeitado")
        guardar()
        pedido_telegram("editMessageCaption", chat_id=chat_id, message_id=msg["message_id"],
                        caption=(msg.get("caption") or "") + f"\n\n{marca}",
                        reply_markup={"inline_keyboard": []})
        pedido_telegram("answerCallbackQuery", callback_query_id=q["id"],
                        text="Aprovado ✅" if aprovado else "Rejeitado ❌")
        log.info("%s — utilizador %s", marca, alvo)

        if aprovado:
            enviar_links(alvo, u)
        else:
            enviar(alvo, t_rejeitado(), btn_depositar())

# ───────────────────────── PEDIDOS DE ENTRADA ─────────────────────────
def tratar_pedido_entrada(req):
    gid = req["chat"]["id"]
    if not CONFIG_OK or gid not in (CHANNEL, VIP):
        return
    frm = req["from"]
    uid = frm["id"]
    u = utilizador(uid, frm)
    if u["fase"] == "aprovado":
        pedido_telegram("approveChatJoinRequest", chat_id=gid, user_id=uid)
        return
    if u["fase"] == "menor":
        pedido_telegram("declineChatJoinRequest", chat_id=gid, user_id=uid)
        return
    u["pedido" if gid == CHANNEL else "pedido_vip"] = True
    guardar()
    if u["fase"] in ("novo", "bloqueou"):
        mudar_fase(u, "novo")
        guardar()
        destino = req.get("user_chat_id", uid)
        enviar(destino, f"👀 Vi que pediste para entrar no <b>{esc(NOME_CANAL)}</b>!\n\n"
                        + t_boas_vindas(u["nome"]), BTN_IDADE)

# ───────────────────────── GRUPOS ─────────────────────────
def registar_msg_grupo(m):
    if (m.get("chat") or {}).get("id") != CHANNEL:
        return
    with LOCK:
        lista = ESTADO.setdefault("msgs_tips", [])
        lista.append([m["message_id"], m.get("date", int(time.time()))])
        del lista[:-300]
        guardar_estado()


def tratar_grupo(m):
    chat_id = m["chat"]["id"]
    if m.get("migrate_to_chat_id"):
        log.warning("⚠️ O grupo «%s» mudou de ID: %s → %s. Atualiza o ID no topo do ficheiro "
                    "e reinicia o bot.", m["chat"].get("title", ""), chat_id, m["migrate_to_chat_id"])
        return
    registar_msg_grupo(m)
    cmd = comando((m.get("text") or "").strip())
    if cmd not in ("/id", "/stats", "/limpar"):
        return
    if not e_admin(chat_id, m):
        return

    if cmd == "/id":
        responder_grupo(chat_id, f"🆔 ID deste grupo: <code>{chat_id}</code>", m["message_id"])

    elif cmd == "/stats" and chat_id == ADMIN:
        with LOCK:
            contagem = defaultdict(int)
            for u in UTIL.values():
                contagem[u.get("fase", "novo")] += 1
        nomes = [("novo", "🆕 Novos (sem idade)"), ("18ok", "✅ +18 confirmado"),
                 ("a_registar", "📝 A criar conta"), ("a_enviar", "💰 À espera do depósito"), ("pendente", "⏳ Em análise"),
                 ("aprovado", "🎉 Aprovados"), ("rejeitado", "❌ Rejeitados"),
                 ("menor", "🔞 Menores"), ("bloqueou", "🚫 Bloquearam o bot")]
        linhas = [f"{rot}: <b>{contagem.get(k, 0)}</b>" for k, rot in nomes]
        extra = f"\n🎁 Vagas do sorteio: <b>{vagas_restantes()}/{VAGAS_SORTEIO}</b>" if SORTEIO_ATIVO else ""
        responder_grupo(chat_id, f"📊 <b>{esc(NOME_CANAL)} — estatísticas</b>\n\n"
                                 + "\n".join(linhas) + f"\n\nTotal: <b>{len(UTIL)}</b>" + extra)

    elif cmd == "/limpar" and chat_id == CHANNEL:
        limite = time.time() - 47.5 * 3600
        with LOCK:
            lista = ESTADO.get("msgs_tips", [])
            ids = [mid for mid, ts in lista if ts > limite][-100:]
        if ids:
            pedido_telegram("deleteMessages", chat_id=chat_id, message_ids=ids)
        with LOCK:
            ESTADO["msgs_tips"] = [x for x in ESTADO.get("msgs_tips", []) if x[0] not in ids]
            guardar_estado()
        log.info("/limpar apagou %s mensagens", len(ids))

# ───────────────────────── LEMBRETES ─────────────────────────
def enviar_lembretes():
    hora = datetime.now().hour
    if not (LEMBRETES_SO_ENTRE[0] <= hora < LEMBRETES_SO_ENTRE[1]):
        return
    agora = time.time()
    with LOCK:
        candidatos = list(UTIL.keys())
    for k in candidatos:
        with lock_de(int(k)):
            u = UTIL.get(k)
            if not u or u.get("sem_lembretes") or u["fase"] not in FASES_COM_LEMBRETE:
                continue
            n = u.get("lembretes", 0)
            if n >= len(LEMBRETES_HORAS):
                continue
            if agora - u.get("ultima_acao", agora) < LEMBRETES_HORAS[n] * 3600:
                continue
            texto, botoes = texto_lembrete(u["fase"], n, u.get("nome"))
            if not texto:
                continue
            u["lembretes"] = n + 1
            guardar()
            enviar(int(k), texto, botoes, escrever=False)
            time.sleep(0.1)


def ciclo_lembretes():
    while True:
        time.sleep(300)
        try:
            enviar_lembretes()
        except Exception:
            log.exception("Erro nos lembretes")

# ───────────────────────── CICLO PRINCIPAL ─────────────────────────
def tratar_update(up):
    try:
        if "message" in up:
            m = up["message"]
            if m["chat"]["type"] == "private":
                with lock_de(m["from"]["id"]):
                    tratar_privado(m)
            else:
                tratar_grupo(m)
        elif "channel_post" in up:
            registar_msg_grupo(up["channel_post"])
        elif "callback_query" in up:
            q = up["callback_query"]
            with lock_de(q["from"]["id"]):
                tratar_callback(q)
        elif "chat_join_request" in up:
            r = up["chat_join_request"]
            with lock_de(r["from"]["id"]):
                tratar_pedido_entrada(r)
    except Exception:
        log.exception("Erro a tratar update %s", up.get("update_id"))


def problemas_config():
    """Diz, campo a campo, o que falta na configuração."""
    p = []
    if not CHANNEL:
        p.append(f'CHANNEL_ID = "{CHANNEL_ID}" → mete o ID do grupo das tips (ex.: "-1001234567890")')
    if not VIP and str(VIP_GROUP_ID).strip() != "":
        p.append(f'VIP_GROUP_ID = "{VIP_GROUP_ID}" → mete o ID do grupo VIP, ou deixa "" se não houver VIP')
    if not ADMIN:
        p.append(f'ADMIN_GROUP_ID = "{ADMIN_GROUP_ID}" → mete o ID do grupo dos admins')
    if not AFFILIATE_LINK.startswith("http"):
        p.append(f'AFFILIATE_LINK = "{AFFILIATE_LINK}" → tem de começar por https://')
    if not NOME_CASA or NOME_CASA == "COLOCA_AQUI":
        p.append('NOME_CASA = "COLOCA_AQUI" → mete o nome da casa de apostas (ex.: "Betano")')
    return p


def verificar_grupos(bot_id):
    """Ao arrancar, confirma que o bot está em cada grupo e tem as permissões certas."""
    grupos = [("CHANNEL_ID (grupo das tips)", CHANNEL, True),
              ("VIP_GROUP_ID (grupo VIP)", VIP, True),
              ("ADMIN_GROUP_ID (grupo dos admins)", ADMIN, False)]
    tudo_ok = True
    for nome, gid, precisa_convidar in grupos:
        if not gid:
            continue
        r = pedido_telegram("getChat", chat_id=gid)
        if not r.get("ok"):
            tudo_ok = False
            log.error("❌ %s = %s: o bot não encontra este grupo. Ou o ID está errado, ou o bot "
                      "não foi adicionado ao grupo, ou o grupo mudou de ID (virou supergrupo). "
                      "Adiciona o bot ao grupo, escreve /id lá dentro e copia o ID novo.", nome, gid)
            continue
        titulo = r["result"].get("title", "")
        m = pedido_telegram("getChatMember", chat_id=gid, user_id=bot_id)
        estado = (m.get("result") or {}).get("status")
        if precisa_convidar:
            pode = estado == "creator" or (estado == "administrator"
                                           and m["result"].get("can_invite_users"))
            if not pode:
                tudo_ok = False
                log.error("❌ %s («%s»): o bot tem de ser ADMIN com a permissão "
                          "«Convidar utilizadores» (estado atual: %s).", nome, titulo, estado)
                continue
        elif estado not in ("member", "administrator", "creator"):
            tudo_ok = False
            log.error("❌ %s («%s»): o bot não é membro deste grupo (estado: %s).",
                      nome, titulo, estado)
            continue
        log.info("✅ %s: «%s» ok", nome, titulo)
    if tudo_ok:
        log.info("✅ Todos os grupos estão bem configurados.")


def main():
    if not BOT_TOKEN or BOT_TOKEN == "COLOCA_AQUI":
        print("❌ Falta o BOT_TOKEN no topo do ficheiro.")
        if sys.stdin and sys.stdin.isatty():
            input("Carrega Enter para fechar...")
        else:
            time.sleep(60)
        sys.exit(1)

    eu = pedido_telegram("getMe")
    if not eu.get("ok"):
        print("❌ O token não é válido (ou não há internet). Confirma o BOT_TOKEN.")
        sys.exit(1)
    log.info("Ligado como @%s", eu["result"].get("username"))

    if not CONFIG_OK:
        log.warning("⚠️ Configuração incompleta: por agora só o /id funciona. Falta corrigir:")
        for problema in problemas_config():
            log.warning("   ❌ %s", problema)
        log.warning("Corrige no topo do bot_aspira.py, guarda (Ctrl+S) e reinicia o bot.")
    else:
        verificar_grupos(eu["result"]["id"])

    pedido_telegram("deleteWebhook")
    pedido_telegram("setMyCommands", scope={"type": "all_private_chats"}, commands=[
        {"command": "start", "description": "Começar / receber o meu acesso"},
        {"command": "banca", "description": "Calcular a gestão de banca (ex.: /banca 50)"},
        {"command": "parar", "description": "Deixar de receber lembretes"},
        {"command": "ajuda", "description": "Ver os comandos"},
    ])

    threading.Thread(target=ciclo_lembretes, daemon=True).start()
    trabalhadores = ThreadPoolExecutor(max_workers=8)
    offset = None
    log.info("%s a correr. Ctrl+C para parar.", NOME_CANAL)

    while True:
        dados = {"timeout": 30, "allowed_updates": ["message", "channel_post",
                                                    "callback_query", "chat_join_request"]}
        if offset:
            dados["offset"] = offset
        r = pedido_telegram("getUpdates", **dados)
        if not r.get("ok"):
            if r.get("error_code") == 409:
                log.error("Erro 409: este token já está a correr noutro sítio (PC ou servidor). "
                          "Fecha o outro antes de abrir este.")
                time.sleep(15)
            else:
                time.sleep(5)
            continue
        for up in r.get("result", []):
            offset = up["update_id"] + 1
            trabalhadores.submit(tratar_update, up)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Bot parado.")
