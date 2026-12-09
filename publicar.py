#!/usr/bin/env python3
"""Publicação diária do Pinky (@pinkybuldogue) na nuvem (GitHub Actions).

Fila neste repositório:
  fila/reels/AAAA-MM-DD_tema.mp4 + .txt (legenda; linhas entre parênteses são notas)  -> 1 por dia a partir das 12h30
  fila/stories/AAAA-MM-DD_tema.mp4                                                  -> 1 por dia a partir das 19h
Sai o mais antigo cuja data já chegou; depois passa para publicados/ (o workflow faz commit).
Chaves: segredo PINKY_CREDENCIAIS (JSON com page_id, page_token, ig_id). Nunca no código.

Uso: python3 publicar.py [auto|reel|story|fila|testar] [--simular] [--forcar]
"""
import datetime
import json
import os
import shutil
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

API = "https://graph.facebook.com/v27.0"
AQUI = os.path.dirname(os.path.abspath(__file__))
REELS = os.path.join(AQUI, "fila", "reels")
STORIES = os.path.join(AQUI, "fila", "stories")
PUBLICADOS = os.path.join(AQUI, "publicados")
ESTADO = os.path.join(AQUI, "estado.json")
REGISTO = os.path.join(AQUI, "registo.log")
LISBOA = ZoneInfo("Europe/Lisbon")
VIDEOS = (".mp4", ".mov")
C = None


def agora():
    return datetime.datetime.now(LISBOA)


def log(msg):
    linha = "%s  %s" % (agora().strftime("%Y-%m-%d %H:%M"), msg)
    print(linha, flush=True)
    with open(REGISTO, "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def pedido(metodo, caminho, campos=None, tentativas=3):
    url = caminho if caminho.startswith("http") else API + caminho
    campos = dict(campos or {})
    for n in range(tentativas):
        if metodo == "GET":
            req = urllib.request.Request(url + "?" + urllib.parse.urlencode(campos))
        else:
            req = urllib.request.Request(url, data=urllib.parse.urlencode(campos).encode(), method=metodo)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raise RuntimeError("Erro da Meta (%s): %s" % (e.code, e.read().decode()[:500]))
        except (OSError, socket.timeout):
            if n == tentativas - 1:
                raise
            time.sleep(20)


def enviar_binario(url, caminho):
    with open(caminho, "rb") as f:
        dados = f.read()
    req = urllib.request.Request(url, data=dados, method="POST")
    req.add_header("Authorization", "OAuth " + C["page_token"])
    req.add_header("offset", "0")
    req.add_header("file_size", str(len(dados)))
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError("Erro no envio do vídeo (%s): %s" % (e.code, e.read().decode()[:500]))


def esperar_ig(contentor, nome):
    for _ in range(90):
        e = pedido("GET", "/%s" % contentor, {"fields": "status_code", "access_token": C["page_token"]})
        if e.get("status_code") == "FINISHED":
            return
        if e.get("status_code") == "ERROR":
            raise RuntimeError("O Instagram recusou o %s." % nome)
        time.sleep(10)
    raise RuntimeError("O Instagram demorou demasiado a processar o %s." % nome)


def ig_video(caminho, campos, nome):
    campos = dict(campos, upload_type="resumable", access_token=C["page_token"])
    contentor = pedido("POST", "/%s/media" % C["ig_id"], campos)["id"]
    enviar_binario("https://rupload.facebook.com/ig-api-upload/%s/%s" % (API.rsplit("/", 1)[1], contentor), caminho)
    esperar_ig(contentor, nome)
    pedido("POST", "/%s/media_publish" % C["ig_id"], {"creation_id": contentor, "access_token": C["page_token"]})


def fb_reel(caminho, legenda):
    ini = pedido("POST", "/%s/video_reels" % C["page_id"], {"upload_phase": "start", "access_token": C["page_token"]})
    enviar_binario(ini["upload_url"], caminho)
    pedido("POST", "/%s/video_reels" % C["page_id"], {"upload_phase": "finish", "video_id": ini["video_id"],
                                                      "video_state": "PUBLISHED", "description": legenda,
                                                      "access_token": C["page_token"]})


def estado():
    try:
        with open(ESTADO, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def marcar(chave):
    e = estado(); e[chave] = agora().date().isoformat()
    with open(ESTADO, "w", encoding="utf-8") as f:
        json.dump(e, f, indent=2)


def com_data(pasta):
    res = []
    for n in sorted(os.listdir(pasta)):
        if n.startswith(".") or not n.lower().endswith(VIDEOS):
            continue
        try:
            res.append((datetime.date.fromisoformat(n[:10]), os.path.join(pasta, n)))
        except ValueError:
            pass
    return res


def legenda_de(video):
    txt = os.path.splitext(video)[0] + ".txt"
    if not os.path.exists(txt):
        return None
    with open(txt, encoding="utf-8") as f:
        return "\n".join(l.rstrip() for l in f if not l.strip().startswith("(")).strip() or None


def arquivar(caminhos, tipo):
    destino = os.path.join(PUBLICADOS, tipo); os.makedirs(destino, exist_ok=True)
    for c in caminhos:
        if os.path.exists(c):
            shutil.move(c, os.path.join(destino, os.path.basename(c)))


def reel(simular=False, forcar=False):
    hoje = agora().date()
    if not forcar and estado().get("reel") == hoje.isoformat():
        log("Reel de hoje já saiu."); return
    prontos = [(v, legenda_de(v)) for d, v in com_data(REELS) if d <= hoje]
    for v, l in prontos:
        if not l:
            log("Aviso: %s não tem legenda (.txt), fica à espera." % os.path.basename(v))
    prontos = [(v, l) for v, l in prontos if l]
    if not prontos:
        log("Reel: nada para publicar hoje."); return
    video, legenda = prontos[0]
    if simular:
        log("Reel (simulação): publicaria %s" % os.path.basename(video)); return
    ig_video(video, {"media_type": "REELS", "caption": legenda, "share_to_feed": "true"}, "Reel")
    try:
        fb_reel(video, legenda)
    except Exception as e:  # o Instagram é o principal; o Facebook não deve bloquear
        log("Aviso: Reel saiu no Instagram mas falhou no Facebook: %s" % e)
    arquivar([video, os.path.splitext(video)[0] + ".txt"], "reels")
    marcar("reel")
    log("Reel publicado: %s" % os.path.basename(video))


def story(simular=False, forcar=False):
    hoje = agora().date()
    if not forcar and estado().get("story") == hoje.isoformat():
        log("Story de hoje já saiu."); return
    prontos = [v for d, v in com_data(STORIES) if d <= hoje]
    if not prontos:
        log("Story: nada para publicar hoje."); return
    video = prontos[0]
    if simular:
        log("Story (simulação): publicaria %s" % os.path.basename(video)); return
    ig_video(video, {"media_type": "STORIES"}, "story")
    arquivar([video], "stories")
    marcar("story")
    log("Story publicado: %s" % os.path.basename(video))


def auto(simular=False):
    t = agora()
    if (t.hour, t.minute) >= (12, 30):
        reel(simular)
    if t.hour >= 19:
        story(simular)


def testar():
    pg = pedido("GET", "/%s" % C["page_id"], {"fields": "name", "access_token": C["page_token"]})
    ig = pedido("GET", "/%s" % C["ig_id"], {"fields": "username", "access_token": C["page_token"]})
    print("Teste OK: Página \"%s\", Instagram @%s" % (pg["name"], ig["username"]))


def fila():
    print("REELS");   [print(d, os.path.basename(v), "OK" if legenda_de(v) else "SEM LEGENDA") for d, v in com_data(REELS)]
    print("STORIES"); [print(d, os.path.basename(v)) for d, v in com_data(STORIES)]


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "auto"
    sim, forcar = "--simular" in sys.argv, "--forcar" in sys.argv
    if cmd == "fila":
        fila(); sys.exit(0)
    if not sim:
        bruto = os.environ.get("PINKY_CREDENCIAIS")
        if not bruto:
            sys.exit("Falta o segredo PINKY_CREDENCIAIS.")
        C = json.loads(bruto)
    try:
        {"testar": testar, "auto": lambda: auto(sim), "reel": lambda: reel(sim, forcar), "story": lambda: story(sim, forcar)}[cmd]()
    except Exception as e:
        log("ERRO em '%s': %s" % (cmd, e))
        sys.exit(1)
