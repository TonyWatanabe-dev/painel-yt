# Coletor do Painel YouTube do Tony — sem API key, em paralelo.
# Modo "rapido" (~2-5 s): página do canal (inscritos) + RSS (últimos 15: data, views, likes) de todos os canais.
# Modo "completo" (~20-40 s): + yt-dlp --flat-playlist (/videos e /shorts) para views de TODOS os vídeos.
# Saída: dados.js (window.PAINEL = {...}) + historico.json. Uso: python coletar.py [rapido|completo]
import json, re, os, sys, subprocess, html, urllib.request, threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("PAINEL_DIR", BASE)
CANAIS_FILE = os.path.join(BASE, "canais.txt")
HIST_FILE = os.path.join(DATA, "historico.json")
OUT_FILE = os.path.join(DATA, "dados.js")
JSON_FILE = os.path.join(DATA, "dados.json")
YTDLP = os.environ.get("YTDLP") or (r"C:\Users\Pichau\bin\yt-dlp.exe" if os.name == "nt" else "yt-dlp")
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36",
     "Accept-Language": "en-US", "Cookie": "CONSENT=YES+1; SOCS=CAI"}
LOCK = threading.Lock()
NOWIN = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW

def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=20).read().decode("utf-8", "replace")

def num(s):
    if not s: return None
    m = re.match(r"([\d.,]+)\s*([KMB])?", s.replace(",", ""))
    if not m: return None
    return int(round(float(m.group(1)) * {"K": 1e3, "M": 1e6, "B": 1e9}.get(m.group(2), 1)))

def pagina(cid):
    h = get(f"https://www.youtube.com/channel/{cid}?hl=en&gl=US")
    f = lambda p: (re.search(p, h) or [None, None])[1]
    subs_txt = f(r'"content":"([\d.,KMB]+ subscribers?)"')
    if not subs_txt:  # formato novo (dez/2026): "2.42 thousand subscribers, 16 videos"
        m = re.search(r'"accessibilityLabel":"([\d.,]+)\s*(thousand|million|billion)?\s*subscribers?', h)
        if m: subs_txt = m.group(1) + {"thousand": "K", "million": "M", "billion": "B"}.get(m.group(2), "") + " subscribers"
    vids_txt = f(r'"content":"([\d.,K]+) videos?"') or f(r'subscribers?, ([\d.,]+) videos?"') or f(r'"accessibilityLabel":"([\d.,]+) videos?"')
    return {"nome": html.unescape(f(r'<meta property="og:title" content="([^"]*)') or cid),
            "handle": f(r'"canonicalBaseUrl":"(/@[^"]+)"'),
            "avatar": f(r'<meta property="og:image" content="([^"]*)'),
            "descricao": html.unescape(f(r'<meta property="og:description" content="([^"]*)') or ""),
            "inscritos": num(subs_txt), "inscritos_txt": subs_txt,
            "videos_count": num(vids_txt)}

def rss(cid):
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "media": "http://search.yahoo.com/mrss/"}
    root = ET.fromstring(get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
    out = {}
    for e in root.findall("a:entry", ns):
        vid = e.find("yt:videoId", ns).text
        g = e.find("media:group", ns)
        st = g.find("media:community/media:statistics", ns)
        rt = g.find("media:community/media:starRating", ns)
        out[vid] = {"id": vid, "titulo": e.find("a:title", ns).text, "publicado": e.find("a:published", ns).text,
                    "views": int(st.get("views")) if st is not None else None,
                    "likes": int(rt.get("count")) if rt is not None else None,
                    "short": "/shorts/" in e.find("a:link", ns).get("href", "")}
    return out

def flat(cid, aba):
    try:
        r = subprocess.run([YTDLP, "--flat-playlist", "-J", "--no-warnings",
                            f"https://www.youtube.com/channel/{cid}/{aba}"],
                           capture_output=True, text=True, encoding="utf-8", timeout=120, creationflags=NOWIN)
        d = json.loads(r.stdout) or {}
        if not isinstance(d, dict): return []
    except Exception:
        return []  # aba inexistente
    return [{"id": e["id"], "titulo": e.get("title"), "views": e.get("view_count"),
             "duracao": e.get("duration"), "short": aba == "shorts"} for e in (d.get("entries") or []) if e and e.get("id")]

def comentarios(vid):
    """Nº de comentários lido da página do vídeo (painel 'Comments' -> contextualInfo). 0 se a seção existe sem número;
    None se comentários desativados/erro."""
    try:
        h = get(f"https://www.youtube.com/watch?v={vid}&hl=en&gl=US")
    except Exception:
        return None
    m = re.search(r'"title":\{"runs":\[\{"text":"Comments"\}\]\},"contextualInfo":\{"runs":\[\{"text":"([\d.,KMB]+)"', h)
    if m: return num(m.group(1))
    if '"targetId":"comments-section"' in h or '"panelIdentifier":"engagement-panel-comments-section"' in h: return 0
    return None

def ultimo(hv):
    s = hv.get("serie") or []
    return s[-1][1] if s else None

def ler_ocultos():
    for p in (os.path.join(DATA, "ocultos.txt"), os.path.join(BASE, "ocultos.txt")):
        if os.path.exists(p):
            return {l.split("#")[0].strip() for l in open(p, encoding="utf-8") if l.split("#")[0].strip()}
    return set()

def coletar_canal(cid, hist_videos, completo, pool, ocultos=frozenset()):
    c = {"id": cid, "erro": None}
    fl = [pool.submit(flat, cid, a) for a in ("videos", "shorts")] if completo else []
    try: c.update(pagina(cid))
    except Exception as ex: c["erro"] = f"pagina: {ex}"
    try: r = rss(cid)
    except Exception as ex: r = {}; c["erro"] = f"rss: {ex}"
    vids = {}
    # base: lista conhecida (protege contra RSS/yt-dlp que às vezes voltam vazios)
    for vid, hv in hist_videos.items():
        if hv.get("canal") == cid and not hv.get("removido"):
            vids[vid] = {"id": vid, "titulo": hv.get("titulo"), "views": ultimo(hv),
                         "duracao": hv.get("duracao"), "short": hv.get("short", False)}
    vistos = set(r)
    if completo:
        listas = [f.result() for f in fl]
        for v in (x for l in listas for x in l): vistos.add(v["id"])
        c["_lista_ok"] = any(listas)
        for l in listas:
            for v in l:
                old = vids.get(v["id"], {})
                if v.get("views") is None: v["views"] = old.get("views")
                vids[v["id"]] = v
    c["_vistos"] = vistos
    for vid, v in r.items():
        base = vids.get(vid, {})
        merged = {**base, **{k: val for k, val in v.items() if val is not None}}
        if base.get("short"): merged["short"] = True
        merged["views"] = max([x for x in (base.get("views"), v.get("views")) if x is not None], default=None)
        vids[vid] = merged
    for vid, v in vids.items():
        old = hist_videos.get(vid, {})
        for k in ("publicado", "likes", "duracao", "comentarios"):
            if v.get(k) is None: v[k] = old.get(k)
        if v.get("views") is None: v["views"] = ultimo(old)
    # some quem saiu do ar (ausente em 2 coletas completas seguidas) e quem o Tony apagou no painel
    for vid in list(vids):
        hv = hist_videos.get(vid, {})
        if vid in ocultos or (completo and c.get("_lista_ok") and vid not in vistos and hv.get("ausente", 0) >= 1):
            del vids[vid]
    c["videos"] = sorted(vids.values(), key=lambda v: v.get("publicado") or "", reverse=True)
    c["views_total"] = sum(v.get("views") or 0 for v in c["videos"])
    c["likes_total"] = sum(v.get("likes") or 0 for v in c["videos"])
    c["comentarios_total"] = sum(v.get("comentarios") or 0 for v in c["videos"])
    c["n_videos"] = len(c["videos"])
    c["n_shorts"] = sum(1 for v in c["videos"] if v.get("short"))
    return c

BRT = timezone(timedelta(hours=-3))

def dia_brt(iso_ou_dt):
    dt = datetime.fromisoformat(iso_ou_dt) if isinstance(iso_ou_dt, str) else iso_ou_dt
    return dt.astimezone(BRT).strftime("%Y-%m-%d")

def atualizar_diario(hist, snaps):
    """hist['diario'][AAAA-MM-DD][canal] = último valor do dia (Brasília) de views/inscritos/videos."""
    d = hist.setdefault("diario", {})
    for s in snaps:
        dia = dia_brt(s["t"])
        for cid, v in (s.get("canais") or {}).items():
            d.setdefault(dia, {})[cid] = {k: v.get(k) for k in ("views", "inscritos", "videos", "comentarios")}
    for k in sorted(d)[:-400]: del d[k]

# ---------- concorrentes ----------
CONC_MIN = 50 * 60  # coleta dos concorrentes no máximo a cada ~50 min

def arquivo_conc():
    return os.path.join(DATA, "concorrentes.txt")

def ler_concorrentes():
    """Linhas 'UCmeu  UCconc|@handle|link  # nome' -> [(meu, UCconc)]. Resolve @handles e regrava."""
    path = arquivo_conc()
    if not os.path.exists(path): return []
    out, novas, mudou = [], [], False
    for l in open(path, encoding="utf-8").read().splitlines():
        corpo = l.split("#")[0].split()
        if len(corpo) < 2: novas.append(l); continue
        meu, ent = normalizar(corpo[0]), normalizar(corpo[1])
        if not meu or not ent: novas.append(l); continue
        if not ent.startswith("UC"):
            try: uc = resolver(ent)
            except Exception: uc = None
            if not uc: novas.append(l); continue
            l = f"{meu}  {uc}  # {l.split('#', 1)[1].strip() if '#' in l else ent}"; ent = uc; mudou = True
        if (meu, ent) in out or ent == meu: mudou = True; continue
        out.append((meu, ent)); novas.append(l)
    if mudou: open(path, "w", encoding="utf-8").write("\n".join(novas) + "\n")
    return out

def coletar_conc(cid):
    c = {"id": cid, "erro": None}
    try: c.update(pagina(cid))
    except Exception as ex: c["erro"] = f"pagina: {ex}"
    try: r = rss(cid)
    except Exception as ex: r = {}; c["erro"] = f"rss: {ex}"
    c.pop("descricao", None)
    c["videos"] = sorted(r.values(), key=lambda v: v.get("publicado") or "", reverse=True)
    return c

def afinar(serie, now, chave=lambda x: x[0]):
    """Tudo das últimas 48h; antes disso, 1 ponto por hora (histórico não incha)."""
    lim = (now - timedelta(hours=48)).isoformat(timespec="seconds")
    out, vistos = [], set()
    for p in serie:
        t = chave(p)
        if t >= lim: out.append(p); continue
        if t[:13] not in vistos: vistos.add(t[:13]); out.append(p)
    return out

def normalizar(s):
    """Link/@handle/ID -> 'UC...' ou '@handle' (None se não reconhecer)."""
    s = (s or "").split("#")[0].strip()
    m = re.search(r"(UC[\w-]{22})", s)
    if m: return m.group(1)
    m = re.search(r"@([\w.\-]+)", s)
    if m: return "@" + m.group(1)
    return None

def resolver(ent):
    """'@handle' -> 'UC...' lendo a página do canal."""
    if ent.startswith("UC"): return ent
    h = get(f"https://www.youtube.com/{ent}?hl=en")
    m = re.search(r'"externalId":"(UC[\w-]{22})"', h) or re.search(r'"channelId":"(UC[\w-]{22})"', h)
    return m.group(1) if m else None

def arquivo_canais():
    p = os.path.join(DATA, "canais.txt")
    return p if os.path.exists(p) else CANAIS_FILE

def ler_canais():
    """Lê canais.txt (aceita links/@handles), resolve para UC... e regrava o arquivo já resolvido."""
    if os.environ.get("CANAIS") and not os.path.exists(arquivo_canais()):
        return [i.strip() for i in os.environ["CANAIS"].split(",") if i.strip()]
    path = arquivo_canais()
    linhas = open(path, encoding="utf-8").read().splitlines()
    ids, novas, mudou = [], [], False
    for l in linhas:
        ent = normalizar(l)
        if not ent: novas.append(l); continue
        if not ent.startswith("UC"):
            try:
                uc = resolver(ent)
            except Exception:
                uc = None
            if uc:
                l = f"{uc}  # {ent}"; ent = uc; mudou = True
            else:
                novas.append(l); continue  # tenta de novo na próxima
        if ent not in ids: ids.append(ent); novas.append(l)
        else: mudou = True  # duplicado removido
    if mudou:
        open(path, "w", encoding="utf-8").write("\n".join(novas) + "\n")
    return ids

def gravar(path, txt, backup=False):
    """Escrita à prova de desligamento: grava .tmp com fsync e troca; guarda cópia .ok do último bom."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(txt); f.flush(); os.fsync(f.fileno())
    if backup and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f: json.load(f)
            os.replace(path, path + ".ok")
        except Exception:
            pass
    os.replace(tmp, path)

def carregar_hist():
    """historico.json; se corrompido (ex.: PC desligou no meio da gravação) usa a cópia .ok, depois o gist."""
    for p in (HIST_FILE, HIST_FILE + ".ok"):
        try:
            with open(p, encoding="utf-8") as f: h = json.load(f)
            if isinstance(h, dict) and "snapshots" in h: return h
        except Exception:
            pass
    gid = os.environ.get("GIST_ID") or "9f6dfcef3d75c567a8cd6bf7a32c6538"
    try:
        import gist_sync
        tok = os.environ.get("GIST_TOKEN")
        tp = os.path.join(BASE, ".gist_token")
        if not tok and os.path.exists(tp): tok = open(tp, encoding="utf-8").read().strip()
        g = gist_sync._req(gid, tok)
        f = g["files"].get("historico.json")
        if f:
            txt = f["content"] if not f.get("truncated") else get(f["raw_url"])
            h = json.loads(txt)
            if isinstance(h, dict) and "snapshots" in h: return h
    except Exception:
        pass
    return {"snapshots": [], "videos": {}}

def run(modo="completo"):
    completo = modo == "completo"
    with LOCK:
        ids = ler_canais()
        hist = carregar_hist()
        # canal novo sem lista ainda -> força completo
        conhecidos = {hv.get("canal") for hv in hist["videos"].values()}
        if not completo and any(i not in conhecidos for i in ids) and not hist.get("ultimo_completo"):
            completo, modo = True, "completo"
        now = datetime.now(timezone.utc); agora = now.isoformat(timespec="seconds")
        with ThreadPoolExecutor(16) as pool, ThreadPoolExecutor(len(ids) or 1) as cpool:
            ocultos = ler_ocultos()
            canais = list(cpool.map(lambda i: coletar_canal(i, hist["videos"], completo, pool, ocultos), ids))
            # comentários: completo = todos os vídeos; rápido = só os das últimas 48 h
            lim48 = (now - timedelta(hours=48)).isoformat(timespec="seconds")
            alvo_c = [v for c in canais for v in c["videos"]
                      if completo or (v.get("publicado") or "") >= lim48]
            for v, n in zip(alvo_c, pool.map(lambda v: comentarios(v["id"]), alvo_c)):
                if n is not None: v["comentarios"] = n
            for c in canais:
                c["comentarios_total"] = sum(v.get("comentarios") or 0 for v in c["videos"])
        for c in canais:
            vistos, lista_ok = c.pop("_vistos", set()), c.pop("_lista_ok", False)
            for vid, hv in hist["videos"].items():
                if hv.get("canal") != c["id"]: continue
                if vid in vistos:
                    hv.pop("ausente", None); hv.pop("removido", None)
                elif completo and lista_ok:
                    hv["ausente"] = hv.get("ausente", 0) + 1
                    if hv["ausente"] >= 2: hv["removido"] = True
                if vid in ocultos: hv["removido"] = True
            for v in c["videos"]:
                hv = hist["videos"].setdefault(v["id"], {"canal": c["id"], "serie": []})
                hv["canal"] = c["id"]
                hv.update({k: v.get(k) for k in ("titulo", "publicado", "likes", "duracao", "short", "comentarios") if v.get(k) is not None})
                if "vdia" not in hv:  # 1ª vez: reconstrói views por dia a partir da série antiga
                    hv["vdia"] = {}
                    for t, x in hv["serie"]: hv["vdia"][dia_brt(t)] = x
                if v.get("views") is not None:
                    hv["vdia"][dia_brt(now)] = v["views"]
                    hv["serie"].append([agora, v["views"]])
                    hv["serie"] = afinar(hv["serie"], now)[-400:]
        hist["snapshots"].append({"t": agora, "modo": modo, "canais": {c["id"]: {"inscritos": c.get("inscritos"),
                                  "views": c["views_total"], "videos": c["n_videos"], "likes": c["likes_total"],
                                  "comentarios": c.get("comentarios_total")} for c in canais}})
        hist["snapshots"] = afinar(hist["snapshots"], now, chave=lambda s: s["t"])
        if completo: hist["ultimo_completo"] = agora
        # views/inscritos por dia (Brasília); 1ª vez reconstrói a partir dos snapshots antigos
        atualizar_diario(hist, hist["snapshots"] if "diario" not in hist else hist["snapshots"][-1:])
        # concorrentes (página + RSS), no máximo a cada ~50 min
        pares = ler_concorrentes()
        cc = hist.setdefault("conc", {})
        alvo = sorted({b for _, b in pares})
        ult = hist.get("ultimo_conc")
        velho = not ult or (now - datetime.fromisoformat(ult)).total_seconds() >= CONC_MIN
        faltando = [i for i in alvo if i not in cc]
        fazer = alvo if (completo and velho) else faltando
        if fazer:
            with ThreadPoolExecutor(12) as pool:
                for c in pool.map(coletar_conc, fazer):
                    old = cc.get(c["id"], {})
                    if c.get("erro") and old.get("ultimo"): continue  # mantém o último bom
                    ins = old.get("ins", {})
                    if c.get("inscritos") is not None: ins[dia_brt(now)] = c["inscritos"]
                    for k in sorted(ins)[:-120]: del ins[k]
                    vv = old.get("vviews", {})  # views por vídeo por dia (para views/dia dos concorrentes)
                    for v in c["videos"]:
                        if v.get("views") is not None: vv.setdefault(v["id"], {})[dia_brt(now)] = v["views"]
                    ids_rss = {v["id"] for v in c["videos"]}
                    vv = {k: dict(sorted(x.items())[-15:]) for k, x in vv.items() if k in ids_rss}
                    cc[c["id"]] = {"ultimo": c, "ins": ins, "vviews": vv, "t": agora}
            if completo and velho: hist["ultimo_conc"] = agora
        for k in list(cc):
            if k not in alvo: del cc[k]
        gravar(HIST_FILE, json.dumps(hist, ensure_ascii=False), backup=True)
        for c in canais:
            for v in c["videos"]:
                hv = hist["videos"].get(v["id"], {})
                v["serie"] = hv.get("serie", [])[-60:]
                v["vdia"] = hv.get("vdia", {})
        dias = sorted(hist.get("diario", {}))[-120:]
        conc = []
        for b in sorted({b for _, b in pares}):
            x = cc.get(b)
            if not x: continue
            conc.append({**x["ultimo"], "para": [a for a, bb in pares if bb == b], "ins_dia": x.get("ins", {}),
                         "vviews": x.get("vviews", {}), "coletado": x.get("t")})
        payload = {"atualizado": agora, "ultimo_completo": hist.get("ultimo_completo"), "modo": modo,
                   "canais": canais, "snapshots": hist["snapshots"],
                   "diario": {d: hist["diario"][d] for d in dias}, "concorrentes": conc}
        gravar(OUT_FILE, "window.PAINEL = " + json.dumps(payload, ensure_ascii=False) + ";\n")
        gravar(JSON_FILE, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        return payload

if __name__ == "__main__":
    import time; t = time.time()
    p = run(sys.argv[1] if len(sys.argv) > 1 else "completo")
    if not os.environ.get("GITHUB_ACTIONS"):  # na nuvem (log público) não imprime nomes
        for c in p["canais"]: print(c.get("nome"), c.get("inscritos"), c["views_total"], c["n_videos"], c["erro"] or "")
    else:
        print("canais:", len(p["canais"]), "erros:", sum(1 for c in p["canais"] if c["erro"]),
              "videos:", sum(c["n_videos"] for c in p["canais"]))
    print("OK", p["atualizado"], p["modo"], f"{time.time()-t:.1f}s")
