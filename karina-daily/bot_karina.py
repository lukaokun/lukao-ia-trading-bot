#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bot de entrada — KARINA DAILY 💅🏻

Fala em privado com cada pessoa, confirma +18, leva-a a depositar na DBBET
pelo link de afiliado e, depois de um admin aprovar o print, entrega um link
pessoal (uso único) para o grupo KARINA DAILY.

Requisitos: Python 3.9+ e a biblioteca requests.
"""

import html
import json
import logging
import os
import secrets
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from logging.handlers import RotatingFileHandler

import requests

try:
    from zoneinfo import ZoneInfo
    FUSO = ZoneInfo("Europe/Lisbon")
except Exception:  # sem tzdata: usa a hora do sistema
    FUSO = None

# ============================================================
# CONFIGURAÇÃO — só precisas de mexer aqui
# ============================================================
BOT_TOKEN = "COLOQUE_AQUI"        # dado pelo @BotFather
CHANNEL_ID = "COLOQUE_AQUI"       # grupo KARINA DAILY (-100…)
ADMIN_GROUP_ID = "COLOQUE_AQUI"   # grupo dos admins, onde chegam os prints (-100…)
AFFILIATE_LINK = "COLOQUE_AQUI"   # link de afiliado da DBBET

NOME_CANAL = "KARINA DAILY 💅🏻"
NOME_INFLUENCER = "Karina"
NOME_CASINO = "DBBET"
DEPOSITO_MINIMO = 30             # €
PREMIO_SORTEIO = "GTA VI"
VAGAS_SORTEIO = 0                # 0 = sorteio sem limite de vagas; >0 = só as primeiras X pessoas aprovadas

NOME_BOTAO_GRUPO = "💅🏻 ENTRAR NA KARINA DAILY"

SEGUNDOS_ATE_PEDIR_PRINT = 4
LINK_VALIDADE_MINUTOS = 60
LEMBRETES_HORAS = [2, 24, 72]
LEMBRETES_SO_ENTRE = (10, 22)    # hora de Lisboa
SEGUNDOS_A_ESCREVER_PRIVADO = 1.2
INTERVALO_MINIMO_MENSAGENS = 1.5

PREFIXO = "karina"               # nome dos ficheiros de dados
# ============================================================

PASTA = os.path.dirname(os.path.abspath(__file__))
F_UTILIZADORES = os.path.join(PASTA, f"{PREFIXO}_utilizadores.json")
F_ESTADO = os.path.join(PASTA, f"{PREFIXO}_estado.json")
F_LOG = os.path.join(PASTA, f"{PREFIXO}.log")

FASES_COM_LEMBRETES = ("novo", "18ok", "a_enviar", "rejeitado")

# ------------------------------------------------------------
# Log (nunca escreve o token; recomeça quando passa de 5 MB)
# ------------------------------------------------------------
log = logging.getLogger(PREFIXO)
log.setLevel(logging.INFO)
_fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
_fh = RotatingFileHandler(F_LOG, maxBytes=5 * 1024 * 1024, backupCount=0, encoding="utf-8")
_fh.setFormatter(_fmt)
log.addHandler(_fh)
_sh = logging.StreamHandler(sys.stdout)
_sh.setFormatter(_fmt)
log.addHandler(_sh)


def _limpo(texto):
    texto = str(texto)
    if BOT_TOKEN and BOT_TOKEN != "COLOCA_AQUI":
        texto = texto.replace(BOT_TOKEN, "***")
    return texto


def _id_grupo(valor):
    try:
        return int(str(valor).strip())
    except (ValueError, TypeError):
        return None


CHANNEL = _id_grupo(CHANNEL_ID)
ADMIN = _id_grupo(ADMIN_GROUP_ID)
LINK_OK = str(AFFILIATE_LINK).startswith("http")

# ------------------------------------------------------------
# Telegram
# ------------------------------------------------------------
API = f"https://api.telegram.org/bot{BOT_TOKEN}/"
sessao = requests.Session()


class ErroTelegram(Exception):
    def __init__(self, codigo, descricao):
        super().__init__(f"{codigo}: {descricao}")
        self.codigo = codigo
        self.descricao = descricao


def pedido_telegram(metodo, dados=None, timeout=20):
    """Faz um pedido à Bot API. Em 429 espera o retry_after e tenta de novo."""
    for _ in range(5):
        try:
            r = sessao.post(API + metodo, json=dados or {}, timeout=timeout)
            res = r.json()
        except (requests.RequestException, ValueError) as e:
            log.warning("Falha de rede em %s: %s", metodo, _limpo(e))
            time.sleep(3)
            continue
        if res.get("ok"):
            return res.get("result")
        codigo = res.get("error_code", 0)
        descricao = res.get("description", "")
        if codigo == 429:
            espera = (res.get("parameters") or {}).get("retry_after", 5)
            log.warning("429 em %s, a esperar %ss", metodo, espera)
            time.sleep(espera + 0.5)
            continue
        raise ErroTelegram(codigo, descricao)
    raise ErroTelegram(0, f"sem resposta em {metodo}")


# ------------------------------------------------------------
# Dados
# ------------------------------------------------------------
trinco = threading.RLock()


def _carregar(caminho, vazio):
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return vazio
    except Exception as e:
        log.error("Não consegui ler %s (%s). Fiz cópia e comecei vazio.", caminho, e)
        try:
            os.replace(caminho, caminho + f".estragado_{int(time.time())}")
        except OSError:
            pass
        return vazio


def _gravar(caminho, dados):
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, caminho)


utilizadores = _carregar(F_UTILIZADORES, {})
estado = _carregar(F_ESTADO, {"offset": 0, "msgs_grupo": []})
estado.setdefault("offset", 0)
estado.setdefault("msgs_grupo", [])


def guardar_utilizadores():
    with trinco:
        _gravar(F_UTILIZADORES, utilizadores)


def guardar_estado():
    with trinco:
        _gravar(F_ESTADO, estado)


_trincos_pessoa = {}


def trinco_pessoa(uid):
    with trinco:
        t = _trincos_pessoa.get(uid)
        if t is None:
            t = _trincos_pessoa[uid] = threading.RLock()
        return t


def obter(uid):
    with trinco:
        return utilizadores.get(str(uid))


def criar(uid, nome, username):
    with trinco:
        u = {
            "nome": nome or "",
            "username": username or "",
            "fase": "novo",
            "desde": time.time(),
            "lembretes": 0,
            "conta_id": "",
            "pedido": False,
            "sem_lembretes": False,
            "print_n": 0,
            "admin_msg": None,
        }
        utilizadores[str(uid)] = u
        guardar_utilizadores()
        return u


def mudar_fase(u, fase):
    with trinco:
        u["fase"] = fase
        u["desde"] = time.time()
        u["lembretes"] = 0
        guardar_utilizadores()


def vagas_restantes():
    with trinco:
        aprovados = sum(1 for u in utilizadores.values() if u.get("fase") == "aprovado"
                        or (u.get("fase") == "bloqueou" and u.get("fase_antes") == "aprovado"))
    return max(0, VAGAS_SORTEIO - aprovados)


_ultima_msg = {}


def demasiado_rapido(uid):
    agora = time.time()
    with trinco:
        antes = _ultima_msg.get(uid, 0)
        _ultima_msg[uid] = agora
    return agora - antes < INTERVALO_MINIMO_MENSAGENS


# ------------------------------------------------------------
# Envio
# ------------------------------------------------------------
def marcar_bloqueou(chat_id):
    u = obter(chat_id)
    if u and u.get("fase") != "bloqueou":
        with trinco:
            u["fase_antes"] = u.get("fase")
            u["fase"] = "bloqueou"
            guardar_utilizadores()
        log.info("Utilizador %s bloqueou o bot", chat_id)


def enviar(chat_id, texto, botoes=None, escrever=False, **extra):
    if escrever:
        try:
            pedido_telegram("sendChatAction", {"chat_id": chat_id, "action": "typing"})
        except ErroTelegram:
            pass
        time.sleep(SEGUNDOS_A_ESCREVER_PRIVADO)
    dados = {"chat_id": chat_id, "text": texto, "parse_mode": "HTML",
             "disable_web_page_preview": True}
    if botoes:
        dados["reply_markup"] = {"inline_keyboard": botoes}
    dados.update(extra)
    try:
        return pedido_telegram("sendMessage", dados)
    except ErroTelegram as e:
        if e.codigo == 403 and isinstance(chat_id, int) and chat_id > 0:
            marcar_bloqueou(chat_id)
        else:
            log.warning("sendMessage para %s falhou: %s", chat_id, _limpo(e))
        return None


def privado(uid, texto, botoes=None):
    return enviar(uid, texto, botoes, escrever=True)


def tirar_botoes(chat_id, message_id):
    try:
        pedido_telegram("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id,
                                                   "reply_markup": {"inline_keyboard": []}})
    except ErroTelegram:
        pass


# ------------------------------------------------------------
# Textos
# ------------------------------------------------------------
def esc(t):
    return html.escape(str(t or ""), quote=False)


def nome_de(u, uid=None):
    return esc((u or {}).get("nome") or "") or "tu"


CANAL_B = f"<b>{esc(NOME_CANAL)}</b>"
RODAPE_LEMBRETE = "\n\n<i>Não queres receber lembretes? Escreve /parar.</i>"

BOTOES_IDADE = [[{"text": "✅ Sim, tenho 18 anos ou mais", "callback_data": "idade_sim"}],
                [{"text": "❌ Não", "callback_data": "idade_nao"}]]
BOTAO_ACESSO = [[{"text": "🔥 QUERO ACESSO", "callback_data": "quero"}]]


def botao_depositar():
    if LINK_OK:
        return [[{"text": "💰 DEPOSITAR", "url": AFFILIATE_LINK}]]
    return None


def txt_inicio(nome):
    return (f"Olá, {nome}! 👋 Daqui é a {esc(NOME_INFLUENCER)} 💅🏻\n\n"
            f"Antes de te explicar como entrar na {CANAL_B}, confirma-me só que tens 18 anos ou mais.")


def txt_boas_vindas(nome):
    return (f"Boas, {nome}! 💅🏻 Que bom ter-te por aqui!\n\n"
            f"Na {CANAL_B} faço sorteios, partilho as minhas novidades e muito mais, tudo em primeira mão. ✨")


def txt_oferta():
    premio = f"<b>{esc(PREMIO_SORTEIO)}</b>"
    if VAGAS_SORTEIO > 0:
        r = vagas_restantes()
        if r == 0:
            texto = (f"Como agradecimento, vou-te dar <b>ACESSO GRATUITO</b> à {CANAL_B}! 💎\n\n"
                     f"As vagas do sorteio do {premio} já estão todas preenchidas, "
                     "mas vêm aí mais sorteios e surpresas. ✨")
        else:
            vagas = "Já só resta <b>1 vaga</b>" if r == 1 else f"Já só restam <b>{r} vagas</b>"
            texto = (f"Como agradecimento, vou-te dar <b>ACESSO GRATUITO</b> à {CANAL_B}, "
                     f"onde vou sortear um {premio} entre as primeiras {VAGAS_SORTEIO} pessoas! 🎮🎁\n\n"
                     f"⚠️ {vagas}, por isso tens de ser rápido!")
    else:
        texto = (f"Como agradecimento, vou-te dar <b>ACESSO GRATUITO</b> à {CANAL_B}, "
                 f"onde vou sortear um {premio}! 🎮🎁")
    return texto + "\n\n🔞 +18 · Joga com responsabilidade."


def txt_deposito():
    c = esc(NOME_CASINO)
    return (f"Para libertares o teu acesso, só tens de fazer um depósito mínimo de "
            f"<b>{DEPOSITO_MINIMO}€</b> na <b>{c}</b>, o nosso casino parceiro. 💰\n\n"
            f"O dinheiro continua a ser teu: fica na tua conta da {c}.\n\n"
            "🔞 Deposita só o que podes perder.")


def txt_pedir_print():
    return ("📸 Depois de depositares, envia-me aqui um print onde se veja:\n"
            "✅ o depósito feito (valor e data)\n"
            f"✅ o ID da tua conta da {esc(NOME_CASINO)}")


TXT_RECEBIDO = ("📥 Recebi, obrigada! A minha equipa já está a verificar. "
                "Assim que estiver tudo ok mando-te aqui o teu link 🔐")
TXT_EM_ANALISE = "⏳ Já tenho o teu comprovativo em análise. Assim que a equipa validar, mando-te aqui o teu link 🔐"
TXT_MENOR = "Obrigada pela sinceridade! 🙏 Esta comunidade é só para maiores de 18 anos."
TXT_SEM_START = "Escreve /start para começarmos 💅🏻"
TXT_AJUDA = ("💅🏻 <b>Comandos</b>\n\n"
             "/start — começar ou receber o teu link outra vez\n"
             "/parar — deixar de receber lembretes\n"
             "/ajuda — ver esta lista")


def txt_aprovado():
    return (f"🎉 Depósito confirmado! Já fazes parte da {CANAL_B}!\n\n"
            f"O link é só teu, funciona uma vez e vale {LINK_VALIDADE_MINUTOS} minutos.")


def txt_links_novos():
    return (f"🔐 Aqui tens o teu link novo. É só teu, funciona uma vez "
            f"e vale {LINK_VALIDADE_MINUTOS} minutos.")


def txt_rejeitado():
    return ("😕 Não consegui validar o teu depósito. Vê se o print mostra o depósito "
            f"(mínimo {DEPOSITO_MINIMO}€ e data) e o ID da tua conta da {esc(NOME_CASINO)}. "
            "Depois manda-me outro print aqui.")


def lembrete(u):
    """Devolve (texto, botões) do próximo lembrete para a fase da pessoa."""
    nome = nome_de(u)
    n = u.get("lembretes", 0)
    fase = u.get("fase")
    if fase == "novo":
        return (f"Olá, {nome}! 💅🏻 Ainda não me confirmaste a tua idade. "
                f"Confirma aqui em baixo para te mostrar como entrar na {CANAL_B}.", BOTOES_IDADE)
    if fase == "18ok":
        textos = [
            f"Olá, {nome}! 💎 O teu acesso gratuito à {CANAL_B} continua à tua espera.",
            f"{nome}, o sorteio do <b>{esc(PREMIO_SORTEIO)}</b> continua 🎮 Ainda vais a tempo de entrar!",
            "Último lembrete 💅🏻 Se quiseres entrar, o acesso continua aberto. "
            "Lembra-te: deposita só o que podes perder.",
        ]
        return textos[min(n, 2)], BOTAO_ACESSO
    if fase == "a_enviar":
        return (f"📸 {nome}, falta só o print com o depósito e o ID da tua conta da "
                f"{esc(NOME_CASINO)}. Manda-mo aqui quando puderes!", None)
    if fase == "rejeitado":
        return ("😕 Ainda não consegui validar o teu depósito. Manda-me outro print com o "
                "depósito e o ID da tua conta.", botao_depositar())
    return None, None


# ------------------------------------------------------------
# Passos do fluxo
# ------------------------------------------------------------
def mostrar_deposito(uid, u):
    if not LINK_OK:
        log.error("AFFILIATE_LINK não está preenchido!")
    privado(uid, txt_deposito(), botao_depositar())
    token = secrets.token_hex(4)
    with trinco:
        u["token_print"] = token
    t = threading.Timer(SEGUNDOS_ATE_PEDIR_PRINT, pedir_print_se_ainda, args=(uid, token))
    t.daemon = True
    t.start()


def pedir_print_se_ainda(uid, token):
    try:
        with trinco_pessoa(uid):
            u = obter(uid)
            if u and u.get("fase") in ("a_enviar", "rejeitado") and u.get("token_print") == token:
                privado(uid, txt_pedir_print())
    except Exception:
        log.error("Erro no pedido do print: %s", _limpo(traceback.format_exc()))


def ja_membro(chat_id, uid):
    try:
        m = pedido_telegram("getChatMember", {"chat_id": chat_id, "user_id": uid})
    except ErroTelegram:
        return False
    st = m.get("status")
    return st in ("member", "administrator", "creator") or (st == "restricted" and m.get("is_member"))


def enviar_links(uid, u, reenvio=False):
    botoes, aprovados, falhas = [], [], []
    for chat_id, rotulo, flag in ((CHANNEL, NOME_BOTAO_GRUPO, "pedido"),):
        if chat_id is None:
            falhas.append(rotulo)
            continue
        if ja_membro(chat_id, uid):
            continue
        if u.get(flag):
            with trinco:
                u[flag] = False
            try:
                pedido_telegram("approveChatJoinRequest", {"chat_id": chat_id, "user_id": uid})
                aprovados.append(rotulo)
                continue
            except ErroTelegram as e:
                log.info("Pedido de entrada de %s já não existe (%s), crio link", uid, _limpo(e))
        try:
            link = pedido_telegram("createChatInviteLink", {
                "chat_id": chat_id,
                "name": f"{uid}"[:32],
                "member_limit": 1,
                "expire_date": int(time.time() + LINK_VALIDADE_MINUTOS * 60),
            })
            botoes.append([{"text": rotulo, "url": link["invite_link"]}])
        except ErroTelegram as e:
            log.error("Não consegui criar link para %s em %s: %s", uid, chat_id, _limpo(e))
            falhas.append(rotulo)
    guardar_utilizadores()

    if botoes:
        texto = txt_links_novos() if reenvio else txt_aprovado()
    elif aprovados or not falhas:
        texto = (f"🎉 Depósito confirmado! Já fazes parte da {CANAL_B}! 💅🏻" if not reenvio
                 else f"✅ Já estás dentro da {CANAL_B}! 💅🏻")
    else:
        texto = ""
    if aprovados:
        texto += f"\n\n✅ Já aprovei o teu pedido para entrar na {CANAL_B}. Abre o Telegram e já lá estás!"
    if falhas:
        texto += "\n\n⚠️ Houve um problema a criar o teu acesso. A equipa já foi avisada e vai ajudar-te."
        if ADMIN:
            enviar(ADMIN, f"⚠️ Não consegui criar o link de <code>{uid}</code> para a {esc(NOME_CANAL)}. "
                          "Vê se o bot é admin do grupo com «convidar utilizadores».")
    privado(uid, texto.strip(), botoes or None)


def legenda_admin(uid, u):
    user = f"@{esc(u.get('username'))}" if u.get("username") else "—"
    conta = esc(u.get("conta_id")) or "não indicou"
    return ("📥 <b>Novo comprovativo</b>\n"
            f"👤 {nome_de(u)}\n"
            f"🔗 {user}\n"
            f"🆔 Telegram: <code>{uid}</code>\n"
            f"🎰 Conta {esc(NOME_CASINO)}: <code>{conta}</code>\n"
            f"💰 Depósito mínimo: {DEPOSITO_MINIMO}€\n"
            f"#{u.get('print_n', 0)}")


def comando_start(uid, u, nome, username, desligar_parar=True):
    if u is None:
        u = criar(uid, nome, username)
        privado(uid, txt_inicio(nome_de(u)), BOTOES_IDADE)
        return
    if desligar_parar:
        with trinco:
            u["sem_lembretes"] = False
            guardar_utilizadores()
    fase = u.get("fase")
    if fase == "menor":
        privado(uid, TXT_MENOR)
    elif fase == "aprovado":
        enviar_links(uid, u, reenvio=True)
    elif fase == "pendente":
        privado(uid, TXT_EM_ANALISE)
    elif fase in ("a_enviar", "rejeitado"):
        mostrar_deposito(uid, u)
    elif fase == "18ok":
        privado(uid, txt_oferta(), BOTAO_ACESSO)
    else:
        mudar_fase(u, "novo")
        privado(uid, txt_inicio(nome_de(u)), BOTOES_IDADE)


def receber_print(uid, u, msg):
    if u is None:
        privado(uid, TXT_SEM_START)
        return
    fase = u.get("fase")
    if fase == "menor":
        privado(uid, TXT_MENOR)
        return
    if fase == "novo":
        privado(uid, "Primeiro confirma-me só a tua idade 👇", BOTOES_IDADE)
        return
    if fase == "pendente":
        privado(uid, TXT_EM_ANALISE)
        return
    if fase == "aprovado":
        privado(uid, "✅ O teu depósito já está confirmado! Escreve /start se precisares do link outra vez.")
        return
    if ADMIN is None:
        log.error("ADMIN_GROUP_ID não está preenchido: não posso receber prints!")
        privado(uid, "Ups, houve um problema do meu lado. Tenta outra vez daqui a pouco 🙏")
        return

    legenda = (msg.get("caption") or "").strip()
    if legenda and len(legenda) <= 40:
        u["conta_id"] = legenda
    with trinco:
        u["print_n"] = u.get("print_n", 0) + 1
    n = u["print_n"]
    botoes = [[{"text": "✅ Aprovar", "callback_data": f"apr:{uid}:{n}"},
               {"text": "❌ Rejeitar", "callback_data": f"rej:{uid}:{n}"}]]
    dados = {"chat_id": ADMIN, "caption": legenda_admin(uid, u), "parse_mode": "HTML",
             "reply_markup": {"inline_keyboard": botoes}}
    try:
        if "photo" in msg:
            dados["photo"] = msg["photo"][-1]["file_id"]
            enviada = pedido_telegram("sendPhoto", dados)
        else:
            dados["document"] = msg["document"]["file_id"]
            enviada = pedido_telegram("sendDocument", dados)
    except ErroTelegram as e:
        log.error("Não consegui reenviar o print de %s para os admins: %s", uid, _limpo(e))
        privado(uid, "Ups, houve um problema a receber o teu print. Tenta outra vez daqui a pouco 🙏")
        return
    with trinco:
        u["admin_msg"] = enviada.get("message_id")
    mudar_fase(u, "pendente")
    privado(uid, TXT_RECEBIDO)


def texto_livre(uid, u, texto):
    if u is None:
        privado(uid, TXT_SEM_START)
        return
    fase = u.get("fase")
    if fase in ("a_enviar", "rejeitado", "pendente") and len(texto) <= 40:
        with trinco:
            u["conta_id"] = texto
            guardar_utilizadores()
        if fase == "pendente":
            if ADMIN:
                extra = {"reply_to_message_id": u["admin_msg"],
                         "allow_sending_without_reply": True} if u.get("admin_msg") else {}
                enviar(ADMIN, f"🎰 ID da conta enviado por {nome_de(u)} (<code>{uid}</code>): "
                              f"<code>{esc(texto)}</code>", **extra)
            privado(uid, f"✅ Guardei o ID da tua conta: <code>{esc(texto)}</code>")
        else:
            privado(uid, f"✅ Guardei o ID da tua conta: <code>{esc(texto)}</code>\nAgora só falta o print 📸")
    elif fase == "novo":
        privado(uid, "Primeiro confirma-me só a tua idade 👇", BOTOES_IDADE)
    elif fase == "18ok":
        privado(uid, txt_oferta(), BOTAO_ACESSO)
    elif fase == "aprovado":
        privado(uid, "Escreve /start se precisares do teu link outra vez 🔐")
    elif fase == "menor":
        privado(uid, TXT_MENOR)
    elif fase in ("a_enviar", "rejeitado"):
        privado(uid, txt_pedir_print())


# ------------------------------------------------------------
# Tratamento das atualizações
# ------------------------------------------------------------
def e_imagem(msg):
    if msg.get("photo"):
        return True
    doc = msg.get("document") or {}
    return str(doc.get("mime_type", "")).startswith("image/")


def tratar_privado(msg):
    remetente = msg.get("from") or {}
    uid = remetente.get("id")
    if not uid or remetente.get("is_bot"):
        return
    if demasiado_rapido(uid):
        return
    with trinco_pessoa(uid):
        u = obter(uid)
        if u:
            with trinco:
                if u.get("fase") == "bloqueou":
                    u["fase"] = u.get("fase_antes") or "novo"
                u["nome"] = remetente.get("first_name") or u.get("nome", "")
                u["username"] = remetente.get("username") or ""
        texto = (msg.get("text") or "").strip()

        if texto.startswith("/"):
            cmd = texto.split()[0].split("@")[0].lower()
            if cmd == "/start":
                comando_start(uid, u, remetente.get("first_name"), remetente.get("username"))
            elif cmd == "/parar":
                if u:
                    with trinco:
                        u["sem_lembretes"] = True
                        guardar_utilizadores()
                privado(uid, "Pronto, não te volto a mandar lembretes. 💅🏻 "
                             "Se mudares de ideias, escreve /start.")
            elif cmd == "/ajuda":
                privado(uid, TXT_AJUDA)
            else:
                privado(uid, "Não conheço esse comando. Escreve /ajuda para veres a lista.")
            return

        if e_imagem(msg):
            receber_print(uid, u, msg)
        elif texto:
            texto_livre(uid, u, texto)


def tratar_callback(cq):
    dados = cq.get("data") or ""
    remetente = cq.get("from") or {}
    uid = remetente.get("id")
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")

    def responder(texto=None):
        try:
            d = {"callback_query_id": cq["id"]}
            if texto:
                d["text"] = texto
            pedido_telegram("answerCallbackQuery", d)
        except ErroTelegram:
            pass

    if dados.startswith(("apr:", "rej:")):
        tratar_decisao_admin(cq, dados, remetente, msg, chat_id, responder)
        return

    if chat_id != uid:
        responder()
        return
    if demasiado_rapido(uid):
        responder()
        return
    responder()

    with trinco_pessoa(uid):
        u = obter(uid)
        if u is None:
            u = criar(uid, remetente.get("first_name"), remetente.get("username"))
        if u.get("fase") == "bloqueou":
            u["fase"] = u.get("fase_antes") or "novo"
        fase = u.get("fase")

        if dados == "idade_sim":
            tirar_botoes(chat_id, msg.get("message_id"))
            if fase == "novo":
                mudar_fase(u, "18ok")
                privado(uid, txt_boas_vindas(nome_de(u)))
                privado(uid, txt_oferta(), BOTAO_ACESSO)
            elif fase == "menor":
                privado(uid, TXT_MENOR)
            elif fase == "18ok":
                privado(uid, txt_oferta(), BOTAO_ACESSO)

        elif dados == "idade_nao":
            tirar_botoes(chat_id, msg.get("message_id"))
            if fase == "novo":
                mudar_fase(u, "menor")
                privado(uid, TXT_MENOR)

        elif dados == "quero":
            if fase == "18ok":
                mudar_fase(u, "a_enviar")
                mostrar_deposito(uid, u)
            elif fase in ("a_enviar", "rejeitado"):
                mostrar_deposito(uid, u)
            elif fase == "pendente":
                privado(uid, TXT_EM_ANALISE)
            elif fase == "aprovado":
                enviar_links(uid, u, reenvio=True)
            elif fase == "menor":
                privado(uid, TXT_MENOR)
            else:
                privado(uid, "Primeiro confirma-me só a tua idade 👇", BOTOES_IDADE)


def tratar_decisao_admin(cq, dados, remetente, msg, chat_id, responder):
    if ADMIN is None or chat_id != ADMIN:
        responder("Isto só funciona no grupo dos admins.")
        return
    try:
        acao, alvo, n = dados.split(":")
        alvo, n = int(alvo), int(n)
    except ValueError:
        responder()
        return

    with trinco_pessoa(alvo):
        u = obter(alvo)
        if not u or u.get("fase") != "pendente" or u.get("print_n") != n:
            responder("Este comprovativo já foi tratado.")
            tirar_botoes(chat_id, msg.get("message_id"))
            return
        admin_nome = esc(remetente.get("first_name") or "admin")
        if remetente.get("username"):
            admin_nome += f" (@{esc(remetente['username'])})"

        aprovar = acao == "apr"
        mudar_fase(u, "aprovado" if aprovar else "rejeitado")
        responder("Aprovado ✅" if aprovar else "Rejeitado ❌")
        nota = f"\n\n✅ Aprovado por {admin_nome}" if aprovar else f"\n\n❌ Rejeitado por {admin_nome}"
        try:
            pedido_telegram("editMessageCaption", {
                "chat_id": chat_id, "message_id": msg.get("message_id"),
                "caption": legenda_admin(alvo, u) + nota, "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": []}})
        except ErroTelegram as e:
            log.warning("Não consegui editar a legenda: %s", _limpo(e))
        log.info("%s %s por %s", "Aprovado" if aprovar else "Rejeitado", alvo, remetente.get("id"))

        if aprovar:
            enviar_links(alvo, u)
        else:
            privado(alvo, txt_rejeitado(), botao_depositar())


def tratar_pedido_entrada(req):
    chat_id = (req.get("chat") or {}).get("id")
    remetente = req.get("from") or {}
    uid = remetente.get("id")
    if CHANNEL is None or chat_id != CHANNEL or not uid:
        return
    flag = "pedido"
    with trinco_pessoa(uid):
        u = obter(uid)
        if u and u.get("fase") == "menor":
            try:
                pedido_telegram("declineChatJoinRequest", {"chat_id": chat_id, "user_id": uid})
            except ErroTelegram:
                pass
            return
        if u and (u.get("fase") == "aprovado" or u.get("fase_antes") == "aprovado"):
            try:
                pedido_telegram("approveChatJoinRequest", {"chat_id": chat_id, "user_id": uid})
            except ErroTelegram as e:
                log.warning("Não consegui aprovar pedido de %s: %s", uid, _limpo(e))
            return
        if u is None:
            u = criar(uid, remetente.get("first_name"), remetente.get("username"))
            with trinco:
                u[flag] = True
                guardar_utilizadores()
            privado(uid, txt_inicio(nome_de(u)), BOTOES_IDADE)
            return
        with trinco:
            u[flag] = True
            if u.get("fase") == "bloqueou":
                u["fase"] = u.get("fase_antes") or "novo"
            guardar_utilizadores()
        privado(uid, "Vi que pediste para entrar 💅🏻 Segue só os passos aqui e aprovo-te logo.")
        comando_start(uid, u, remetente.get("first_name"), remetente.get("username"),
                      desligar_parar=False)


def e_admin(chat_id, msg):
    if (msg.get("sender_chat") or {}).get("id") == chat_id:
        return True  # admin anónimo
    uid = (msg.get("from") or {}).get("id")
    try:
        m = pedido_telegram("getChatMember", {"chat_id": chat_id, "user_id": uid})
        return m.get("status") in ("administrator", "creator")
    except ErroTelegram:
        return False


def registar_msg_grupo(msg):
    with trinco:
        estado["msgs_grupo"].append([msg["message_id"], msg.get("date", int(time.time()))])
        estado["msgs_grupo"] = estado["msgs_grupo"][-500:]


def tratar_grupo(msg):
    chat_id = (msg.get("chat") or {}).get("id")
    if CHANNEL is not None and chat_id == CHANNEL:
        registar_msg_grupo(msg)
    texto = (msg.get("text") or "").strip()
    if not texto.startswith("/"):
        return
    cmd = texto.split()[0].split("@")[0].lower()
    if cmd not in ("/id", "/stats", "/limpar"):
        return
    if not e_admin(chat_id, msg):
        return

    if cmd == "/id":
        enviar(chat_id, f"🆔 ID deste grupo: <code>{chat_id}</code>")

    elif cmd == "/stats" and chat_id == ADMIN:
        contagem = {}
        with trinco:
            for u in utilizadores.values():
                contagem[u.get("fase")] = contagem.get(u.get("fase"), 0) + 1
            sem = sum(1 for u in utilizadores.values() if u.get("sem_lembretes"))
            total = len(utilizadores)
        nomes = [("novo", "Não confirmaram idade"), ("18ok", "Confirmaram +18"),
                 ("a_enviar", "Falta o print"), ("pendente", "Print em análise"),
                 ("aprovado", "Aprovados"), ("rejeitado", "Rejeitados"),
                 ("menor", "Menores"), ("bloqueou", "Bloquearam o bot")]
        linhas = [f"• {rot}: <b>{contagem.get(f, 0)}</b>" for f, rot in nomes]
        texto = f"📊 <b>{esc(NOME_CANAL)} — estatísticas</b>\n\n" + "\n".join(linhas)
        texto += f"\n\n🔕 Com /parar: {sem}\n👥 Total: <b>{total}</b>"
        if VAGAS_SORTEIO > 0:
            texto += f"\n🎁 Vagas do sorteio: {vagas_restantes()}/{VAGAS_SORTEIO}"
        enviar(chat_id, texto)

    elif cmd == "/limpar" and chat_id == CHANNEL:
        limite = time.time() - 48 * 3600 + 60
        with trinco:
            recentes = [m for m in estado["msgs_grupo"] if m[1] > limite]
            alvo = [m[0] for m in recentes[-100:]]
            estado["msgs_grupo"] = [m for m in recentes if m[0] not in alvo]
            guardar_estado()
        apagadas = 0
        if alvo:
            try:
                pedido_telegram("deleteMessages", {"chat_id": chat_id, "message_ids": alvo})
                apagadas = len(alvo)
            except ErroTelegram:
                for mid in alvo:
                    try:
                        pedido_telegram("deleteMessage", {"chat_id": chat_id, "message_id": mid})
                        apagadas += 1
                    except ErroTelegram:
                        pass
        log.info("/limpar apagou %s mensagens", apagadas)


def seguro(funcao, *args):
    try:
        funcao(*args)
    except Exception:
        log.error("Erro em %s: %s", funcao.__name__, _limpo(traceback.format_exc()))


executor = ThreadPoolExecutor(max_workers=8)


def despachar(upd):
    if "message" in upd:
        msg = upd["message"]
        tipo = (msg.get("chat") or {}).get("type")
        if tipo == "private":
            executor.submit(seguro, tratar_privado, msg)
        elif tipo in ("group", "supergroup"):
            executor.submit(seguro, tratar_grupo, msg)
    elif "channel_post" in upd:
        msg = upd["channel_post"]
        if CHANNEL is not None and (msg.get("chat") or {}).get("id") == CHANNEL:
            registar_msg_grupo(msg)
    elif "callback_query" in upd:
        executor.submit(seguro, tratar_callback, upd["callback_query"])
    elif "chat_join_request" in upd:
        executor.submit(seguro, tratar_pedido_entrada, upd["chat_join_request"])


# ------------------------------------------------------------
# Lembretes
# ------------------------------------------------------------
def hora_local():
    return datetime.now(FUSO).hour if FUSO else datetime.now().hour


def ciclo_lembretes():
    time.sleep(60)
    while True:
        try:
            inicio, fim = LEMBRETES_SO_ENTRE
            if inicio <= hora_local() < fim:
                with trinco:
                    ids = list(utilizadores.keys())
                for k in ids:
                    uid = int(k)
                    with trinco_pessoa(uid):
                        u = obter(uid)
                        if not u or u.get("sem_lembretes") or u.get("fase") not in FASES_COM_LEMBRETES:
                            continue
                        n = u.get("lembretes", 0)
                        if n >= len(LEMBRETES_HORAS):
                            continue
                        if time.time() - u.get("desde", time.time()) < LEMBRETES_HORAS[n] * 3600:
                            continue
                        texto, botoes = lembrete(u)
                        if not texto:
                            continue
                        with trinco:
                            u["lembretes"] = n + 1
                            guardar_utilizadores()
                        enviar(uid, texto + RODAPE_LEMBRETE, botoes)
                    time.sleep(0.1)
        except Exception:
            log.error("Erro nos lembretes: %s", _limpo(traceback.format_exc()))
        time.sleep(300)


# ------------------------------------------------------------
# Arranque
# ------------------------------------------------------------
def verificar_grupos(bot_id):
    """Ao arrancar, confirma que o bot encontra os grupos e tem as permissões certas."""
    for nome, chat_id in (("CHANNEL_ID (KARINA DAILY)", CHANNEL), ("ADMIN_GROUP_ID (admins)", ADMIN)):
        if chat_id is None:
            continue
        try:
            chat = pedido_telegram("getChat", {"chat_id": chat_id})
        except ErroTelegram as e:
            log.error("%s = %s: o bot não encontra este grupo (%s). Confirma que o bot está "
                      "dentro do grupo e que o ID é o que o /id mostrou (começa por -100).",
                      nome, chat_id, _limpo(e.descricao))
            continue
        try:
            eu = pedido_telegram("getChatMember", {"chat_id": chat_id, "user_id": bot_id})
        except ErroTelegram:
            eu = {}
        st = eu.get("status")
        log.info("%s OK: «%s» (bot é %s)", nome, chat.get("title"), st)
        if chat_id == CHANNEL and not (st == "administrator" and eu.get("can_invite_users")):
            log.error("Na KARINA DAILY o bot tem de ser admin com «convidar utilizadores».")


def main():
    if not BOT_TOKEN or BOT_TOKEN == "COLOCA_AQUI":
        log.error("Falta o BOT_TOKEN no topo do script.")
        sys.exit(1)
    for nome, valor in (("CHANNEL_ID", CHANNEL), ("ADMIN_GROUP_ID", ADMIN)):
        if valor is None:
            log.warning("%s ainda não está preenchido. Usa /id no grupo para o descobrir.", nome)
    if not LINK_OK:
        log.warning("AFFILIATE_LINK ainda não está preenchido.")

    while True:
        try:
            eu = pedido_telegram("getMe")
            pedido_telegram("deleteWebhook", {"drop_pending_updates": False})
            break
        except ErroTelegram as e:
            log.error("Não consegui ligar ao Telegram (%s). Token certo?", _limpo(e))
            time.sleep(10)
    log.info("Bot @%s ligado — %s", eu.get("username"), NOME_CANAL)
    verificar_grupos(eu.get("id"))

    threading.Thread(target=ciclo_lembretes, daemon=True).start()

    while True:
        try:
            atualizacoes = pedido_telegram("getUpdates", {
                "offset": estado.get("offset", 0),
                "timeout": 30,
                "allowed_updates": ["message", "channel_post", "callback_query", "chat_join_request"],
            }, timeout=45)
        except ErroTelegram as e:
            if e.codigo == 409:
                log.error("Erro 409: este token já está a correr noutro sítio (PC ou servidor). Desliga o outro.")
                time.sleep(15)
            else:
                log.warning("getUpdates falhou: %s", _limpo(e))
                time.sleep(5)
            continue
        if not atualizacoes:
            continue
        for upd in atualizacoes:
            with trinco:
                estado["offset"] = upd["update_id"] + 1
            seguro(despachar, upd)
        guardar_estado()


if __name__ == "__main__":
    main()
