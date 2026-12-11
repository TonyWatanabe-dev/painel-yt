# App do Painel YouTube: servidor local em http://127.0.0.1:8765
# - coleta rápida (inscritos + RSS) a cada 2 min e completa (todos os vídeos) a cada 15 min, em segundo plano
# - /api/data -> dados atuais | /api/refresh?modo=rapido|completo -> coleta na hora
# - /api/canais/add?c=<link|@handle|UC..> | /api/canais/remove?id=UC.. -> edita a lista (gist = fonte única)
import json, os, sys, threading, time, traceback, subprocess
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import coletar, gist_sync, extras

PORT = 8765
RAPIDO_S, COMPLETO_S = 120, 15 * 60
STATE = {"payload": None, "coletando": False, "erro": None}
GIST_ID = "9f6dfcef3d75c567a8cd6bf7a32c6538"  # gist secreto: dados do celular + lista de canais
_TOKEN = {}
CANAIS_LOCK = threading.Lock()

def carregar_cache():
    try:
        txt = open(coletar.OUT_FILE, encoding="utf-8").read()
        STATE["payload"] = json.loads(txt[txt.index("=") + 1:].strip().rstrip(";"))
    except Exception:
        pass

def token():
    if not _TOKEN.get("t"):
        tf = os.path.join(BASE, ".gist_token")
        t = open(tf).read().strip() if os.path.exists(tf) else ""
        if not t:
            t = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True,
                               creationflags=coletar.NOWIN).stdout.strip()
        _TOKEN["t"] = t
    return _TOKEN["t"]

def canais_gist():
    g = gist_sync._req(GIST_ID, token())
    f = g["files"].get("canais.txt")
    return f["content"] if f else None

def salvar_canais(txt):
    open(coletar.CANAIS_FILE, "w", encoding="utf-8").write(txt)
    gist_sync._req(GIST_ID, token(), json.dumps({"files": {"canais.txt": {"content": txt}}}).encode(), "PATCH")

def sync_canais():
    """Puxa a lista do gist (editada pelo celular) para o canais.txt local."""
    try:
        with CANAIS_LOCK:
            txt = canais_gist()
            local = open(coletar.CANAIS_FILE, encoding="utf-8").read()
            if txt is None: salvar_canais(local)
            elif txt != local: open(coletar.CANAIS_FILE, "w", encoding="utf-8").write(txt)
    except Exception:
        _TOKEN.pop("t", None)

def gist_arquivo(nome):
    f = gist_sync._req(GIST_ID, token())["files"].get(nome)
    return f["content"] if f else None

def sync_ocultos():
    try:
        txt = gist_arquivo("ocultos.txt")
        if txt is not None: open(os.path.join(BASE, "ocultos.txt"), "w", encoding="utf-8").write(txt)
    except Exception:
        pass

def ocultar_video(vid):
    if not vid or not __import__("re").fullmatch(r"[\w-]{11}", vid): return "ID de vídeo inválido."
    with CANAIS_LOCK:
        try: txt = gist_arquivo("ocultos.txt") or ""
        except Exception: txt = ""
        p = os.path.join(BASE, "ocultos.txt")
        if not txt and os.path.exists(p): txt = open(p, encoding="utf-8").read()
        if vid not in txt: txt = txt.rstrip("\n") + ("\n" if txt.strip() else "") + vid + "\n"
        open(p, "w", encoding="utf-8").write(txt)
        gist_sync._req(GIST_ID, token(), json.dumps({"files": {"ocultos.txt": {"content": txt}}}).encode(), "PATCH")
    return None

CONC_FILE = os.path.join(BASE, "concorrentes.txt")
DOBRA = {"rodando": None, "erro": None}

def sync_conc():
    """concorrentes.txt: gist é a fonte; se o gist não tem, sobe o local."""
    try:
        with CANAIS_LOCK:
            txt = gist_arquivo("concorrentes.txt")
            local = open(CONC_FILE, encoding="utf-8").read() if os.path.exists(CONC_FILE) else ""
            if txt is None:
                if local: gist_sync._req(GIST_ID, token(), json.dumps({"files": {"concorrentes.txt": {"content": local}}}).encode(), "PATCH")
            elif txt != local: open(CONC_FILE, "w", encoding="utf-8").write(txt)
    except Exception:
        pass

def salvar_conc(txt):
    open(CONC_FILE, "w", encoding="utf-8").write(txt)
    gist_sync._req(GIST_ID, token(), json.dumps({"files": {"concorrentes.txt": {"content": txt or "# concorrentes\n"}}}).encode(), "PATCH")

def editar_conc(para, add=None, remove=None):
    if not para or not para.startswith("UC"): return "Canal inválido."
    with CANAIS_LOCK:
        try: txt = gist_arquivo("concorrentes.txt")
        except Exception: txt = None
        if txt is None: txt = open(CONC_FILE, encoding="utf-8").read() if os.path.exists(CONC_FILE) else ""
        linhas = [l for l in txt.splitlines() if l.strip()]
        if add:
            ent = coletar.normalizar(add)
            if not ent: return "Não reconheci o canal. Cole o link, o @handle ou o ID (UC...)."
            uc = coletar.resolver(ent)
            if not uc: return "Não achei esse canal no YouTube."
            if uc == para: return "Esse é o próprio canal."
            for l in linhas:
                c = l.split("#")[0].split()
                if len(c) >= 2 and c[0] == para and coletar.normalizar(c[1]) == uc: return "Esse concorrente já está na lista."
            linhas.append(f"{para}  {uc}  # {ent}")
        if remove:
            linhas = [l for l in linhas if not (l.split("#")[0].split()[:1] == [para] and remove in l.split("#")[0])]
        salvar_conc("\n".join(linhas) + "\n")
    return None

def enviar_extras():
    try:
        if os.path.exists(extras.EXTRAS): gist_sync.enviar(GIST_ID, token(), {"extras.json": extras.EXTRAS})
    except Exception:
        _TOKEN.pop("t", None)

def cuidar_extras(payload):
    """Raio-X do Oráculo -> extras; semeia concorrentes de canais sem nenhum."""
    try:
        mudou = extras.atualizar_raiox()
        rx = extras.ler().get("raiox", {})
        ids = [c["id"] for c in (payload or {}).get("canais", [])]
        novo = extras.semear_concorrentes(CONC_FILE, ids, rx)
        if novo:
            with CANAIS_LOCK: salvar_conc(novo)
        if mudou: enviar_extras()
        return bool(novo)
    except Exception:
        return False

def gerar_dobra(cid):
    p = STATE["payload"] or {}
    c = next((x for x in p.get("canais", []) if x["id"] == cid), None)
    if not c: return "Canal não encontrado."
    DOBRA["rodando"] = cid; DOBRA["erro"] = None
    try:
        extras.gerar_dobra(c, extras.concs_de(p, cid), extras.ler().get("raiox", {}).get(cid))
        enviar_extras()
    except Exception as ex:
        DOBRA["erro"] = f"{c.get('nome')}: {ex}"
        return DOBRA["erro"]
    finally:
        DOBRA["rodando"] = None
    return None

def loop_dobras():
    """Dobra de nichos automática: 1 canal por vez, refaz cada canal 1x por dia."""
    time.sleep(90)
    while True:
        try:
            for c in extras.dobras_vencidas(STATE["payload"])[:1]:
                gerar_dobra(c["id"])
        except Exception:
            pass
        time.sleep(600)

def enviar_celular(antes):
    try:
        gist_sync.enviar(GIST_ID, token(), {"dados_pc.json": coletar.JSON_FILE})
        # só se o coletor resolveu algum @handle nesta rodada, devolve a lista resolvida
        with CANAIS_LOCK:
            local = open(coletar.CANAIS_FILE, encoding="utf-8").read()
            if local != antes and canais_gist() == antes: salvar_canais(local)
    except Exception:
        _TOKEN.pop("t", None)

def coletar_agora(modo, sync=True):
    if sync: sync_canais(); sync_ocultos(); sync_conc()
    conc_antes = open(CONC_FILE, encoding="utf-8").read() if os.path.exists(CONC_FILE) else ""
    STATE["coletando"] = True
    try:
        antes = open(coletar.CANAIS_FILE, encoding="utf-8").read()
        STATE["payload"] = coletar.run(modo); STATE["erro"] = None
        threading.Thread(target=enviar_celular, args=(antes,), daemon=True).start()
        conc_dep = open(CONC_FILE, encoding="utf-8").read() if os.path.exists(CONC_FILE) else ""
        if conc_dep != conc_antes:  # coletor resolveu @handles
            threading.Thread(target=lambda: salvar_conc(conc_dep), daemon=True).start()
        if modo == "completo" and cuidar_extras(STATE["payload"]):
            STATE["payload"] = coletar.run("completo")
    except Exception:
        STATE["erro"] = traceback.format_exc(limit=2)
    finally:
        STATE["coletando"] = False
    return STATE["payload"]

def editar_canais(add=None, remove=None):
    with CANAIS_LOCK:
        txt = canais_gist()
        if txt is None: txt = open(coletar.CANAIS_FILE, encoding="utf-8").read()
        linhas = [l for l in txt.splitlines() if l.strip()]
        if add:
            ent = coletar.normalizar(add)
            if not ent: return "Não reconheci o canal. Cole o link do canal, o @handle ou o ID (UC...)."
            uc = coletar.resolver(ent)
            if not uc: return "Não achei esse canal no YouTube."
            if any(coletar.normalizar(l) == uc for l in linhas): return "Esse canal já está no painel."
            linhas.append(f"{uc}  # {ent}" if ent != uc else uc)
        if remove:
            linhas = [l for l in linhas if coletar.normalizar(l) != remove]
        salvar_canais("\n".join(linhas) + "\n")
    return None

def loop():
    ultimo_completo = 0
    while True:
        modo = "completo" if time.time() - ultimo_completo >= COMPLETO_S else "rapido"
        coletar_agora(modo)
        if modo == "completo": ultimo_completo = time.time()
        time.sleep(RAPIDO_S)

class H(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k): super().__init__(*a, directory=BASE, **k)
    def log_message(self, *a): pass
    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/":
            self.send_response(302); self.send_header("Location", "/painel.html"); self.end_headers(); return
        if u.path == "/api/data":
            return self._json({"dados": STATE["payload"], "coletando": STATE["coletando"], "erro": STATE["erro"]})
        if u.path == "/api/refresh":
            modo = q.get("modo", ["completo"])[0]
            p = coletar_agora("rapido" if modo == "rapido" else "completo")
            return self._json({"dados": p, "coletando": False, "erro": STATE["erro"]})
        if u.path in ("/api/canais/add", "/api/canais/remove"):
            try:
                err = editar_canais(add=q.get("c", [None])[0]) if u.path.endswith("add") \
                    else editar_canais(remove=q.get("id", [None])[0])
            except Exception as ex:
                err = f"Falha: {ex}"
            if err: return self._json({"erro_msg": err}, 400)
            p = coletar_agora("completo", sync=False)
            return self._json({"dados": p, "coletando": False, "erro": STATE["erro"]})
        if u.path == "/api/videos/hide":
            try: err = ocultar_video(q.get("id", [None])[0])
            except Exception as ex: err = f"Falha: {ex}"
            if err: return self._json({"erro_msg": err}, 400)
            p = coletar_agora("rapido", sync=False)
            return self._json({"dados": p, "coletando": False, "erro": STATE["erro"]})
        if u.path == "/api/sair":  # o .vbs chama isto para reiniciar com a versão nova
            self._json({"ok": True})
            threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
            return
        if u.path == "/api/extras":
            ex = extras.ler(); ex["dobra_status"] = DOBRA
            return self._json(ex)
        if u.path in ("/api/conc/add", "/api/conc/remove"):
            para = q.get("para", [None])[0]
            try:
                err = editar_conc(para, add=q.get("c", [None])[0]) if u.path.endswith("add") \
                    else editar_conc(para, remove=q.get("id", [None])[0])
            except Exception as ex:
                err = f"Falha: {ex}"
            if err: return self._json({"erro_msg": err}, 400)
            p = coletar_agora("completo", sync=False)
            return self._json({"dados": p, "coletando": False, "erro": STATE["erro"]})
        if u.path == "/api/dobras/gerar":
            if DOBRA["rodando"]: return self._json({"erro_msg": "Já estou gerando uma dobra, espere ~1 min."}, 409)
            err = gerar_dobra(q.get("id", [None])[0])
            if err: return self._json({"erro_msg": err}, 400)
            ex = extras.ler(); ex["dobra_status"] = DOBRA
            return self._json(ex)
        if u.path == "/api/ping":
            return self._json({"ok": True})
        return super().do_GET()

if __name__ == "__main__":
    carregar_cache()
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    except OSError:
        sys.exit(0)  # já está rodando
    threading.Thread(target=loop, daemon=True).start()
    threading.Thread(target=loop_dobras, daemon=True).start()
    srv.serve_forever()
