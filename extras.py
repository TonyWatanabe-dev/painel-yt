# Extras do Painel YouTube (só no PC): Raio-X do Oráculo, concorrentes sugeridos e "dobra de nichos" por IA.
# Saída: extras.json  {"raiox": {UC: {...}}, "dobras": {UC: {...}}}  — o app envia para o gist (celular lê de lá).
import json, os, re, glob, shutil, subprocess, threading
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
EXTRAS = os.path.join(BASE, "extras.json")
ESTADO = os.path.join(BASE, "extras_estado.json")
RAIOX_DIR = r"C:\Users\Pichau\Oraculo\DADOS\raiox"
NOWIN = 0x08000000 if os.name == "nt" else 0
LOCK = threading.Lock()
DOBRA_HORAS = 24
MODELO = "sonnet"

def _load(p, padrao):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return padrao

def _save(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, p)

def agora(): return datetime.now(timezone.utc).isoformat(timespec="seconds")

# ---------- Raio-X do Oráculo ----------
def raiox():
    """Último Raio-X analisado de cada canal (por id do canal)."""
    out = {}
    for d in glob.glob(os.path.join(RAIOX_DIR, "*")):
        dados, an = _load(os.path.join(d, "dados.json"), None), _load(os.path.join(d, "analise.json"), None)
        if not dados or not an: continue
        cid = ((dados.get("canal") or {}).get("id")) or ""
        if not cid.startswith("UC"): continue
        quando = an.get("quando") or dados.get("coletado_em") or ""
        if cid in out and out[cid]["quando"] >= quando: continue
        n = dados.get("nicho") or {}
        par = []
        for p in n.get("parecidos") or []:
            ia = p.get("ia") or {}
            par.append({k: p.get(k) for k in ("nome", "url", "inscritos", "views_dia", "mediana", "duracao_min",
                                               "formato", "explodindo", "lingua")} |
                       {"gancho": ia.get("gancho"), "porque": ia.get("porque")})
        out[cid] = {"quando": quando, "nota_geral": an.get("nota_geral"), "resumo": an.get("resumo"),
                    "acoes": an.get("acoes") or [], "titulos_novos": an.get("titulos_novos") or [],
                    "areas": [{k: a.get(k) for k in ("area", "nota", "titulo", "diagnostico", "fazer", "aulas")}
                              for a in an.get("areas") or []],
                    "aulas_trilha": an.get("aulas_trilha") or [],
                    "tema": n.get("tema"), "parecidos": par,
                    "virais": [{k: v.get(k) for k in ("id", "titulo", "views", "mult", "canal")}
                               for v in (n.get("virais") or [])[:10]]}
    return out

def semear_concorrentes(conc_path, canais_ids, rx):
    """Canal sem concorrente nenhum + Raio-X com 'parecidos' -> adiciona os 5 maiores (1 vez por canal)."""
    est = _load(ESTADO, {})
    feitos = set(est.get("semeados", []))
    linhas = open(conc_path, encoding="utf-8").read().splitlines() if os.path.exists(conc_path) else []
    tem = {l.split()[0] for l in linhas if l.split() and not l.startswith("#")}
    novas = []
    for cid in canais_ids:
        if cid in feitos or cid in tem or cid not in rx: continue
        par = sorted(rx[cid]["parecidos"], key=lambda p: -(p.get("views_dia") or 0))[:5]
        for p in par:
            m = re.search(r"(@[\w.\-]+|UC[\w-]{22})", p.get("url") or "")
            if m: novas.append(f"{cid}  {m.group(1)}  # {p.get('nome') or ''} (Raio-X)")
        feitos.add(cid)
    est["semeados"] = sorted(feitos); _save(ESTADO, est)
    if not novas: return None
    return "\n".join([l for l in linhas if l.strip()] + novas) + "\n"

# ---------- Dobra de nichos (IA) ----------
def _mediana(a):
    a = sorted(x for x in a if isinstance(x, (int, float)))
    if not a: return None
    m = len(a) // 2
    return a[m] if len(a) % 2 else (a[m - 1] + a[m]) / 2

def _prompt(c, concs, rx):
    vs = [v for v in c.get("videos") or [] if isinstance(v.get("views"), int)]
    med = _mediana([v["views"] for v in vs]) or 1
    linha = lambda v, m: f'- "{v.get("titulo")}" | {v["views"]} views | {v["views"]/max(m,1):.1f}x mediana | {"Short" if v.get("short") else "longo"} | {(v.get("publicado") or "")[:10]}'
    top = sorted(vs, key=lambda v: -v["views"])[:10]
    rec = sorted(vs, key=lambda v: v.get("publicado") or "", reverse=True)[:10]
    out = [f"CANAL: {c.get('nome')} ({c.get('handle') or c['id']}) — {c.get('inscritos')} inscritos, {len(vs)} vídeos, mediana {int(med)} views.",
           f"DESCRIÇÃO: {(c.get('descricao') or '')[:400]}", "", "VÍDEOS QUE MAIS FUNCIONARAM:"]
    out += [linha(v, med) for v in top]
    out += ["", "ÚLTIMOS VÍDEOS:"] + [linha(v, med) for v in rec]
    cv = []
    for k in concs:
        kv = [v for v in k.get("videos") or [] if isinstance(v.get("views"), int)]
        km = _mediana([v["views"] for v in kv]) or 1
        for v in kv:
            if v["views"] >= 2 * km: cv.append((v["views"] / km, k.get("nome"), v))
    if rx:
        for v in rx.get("virais") or []:
            if v.get("titulo"): cv.append((v.get("mult") or 0, v.get("canal"), {"titulo": v["titulo"], "views": v.get("views") or 0}))
    if cv:
        out += ["", "OUTLIERS DOS CONCORRENTES / DO NICHO (título | canal | views | x mediana do canal deles):"]
        out += [f'- "{v.get("titulo")}" | {n} | {v.get("views")} | {m:.1f}x' for m, n, v in sorted(cv, key=lambda x: -x[0])[:15]]
    if rx and rx.get("tema"): out += ["", f"TEMA DO NICHO (Niche Finder): {rx['tema']}"]
    out += ["", """TAREFA: faça a "dobra de nichos" deste canal, no estilo do Dark Planner do Grimório do Mago:
olhe o que JÁ funciona (vídeos acima da mediana e outliers dos concorrentes), descubra o padrão (tema, ângulo, gancho,
formato) e "dobre": aplique o mesmo padrão em temas vizinhos, outros personagens/obras/épocas, outros formatos e
micronichos adjacentes. Nada de copiar título; é modelar o que funciona.
Responda SÓ com JSON válido, sem markdown, neste formato:
{"diagnostico": "2 frases: o que funciona no canal e o gargalo",
 "padroes": ["padrão vencedor 1 (com o número que comprova)", "..."],
 "dobras": [{"ideia": "tema do vídeo", "tipo": "tema|angulo|formato|micronicho", "base": "título do vídeo ou outlier que inspirou",
             "por_que": "1 frase", "titulos": ["título 1", "título 2", "título 3"]}],
 "nichos_vizinhos": [{"nicho": "nome", "por_que": "1 frase", "titulo_exemplo": "..."}],
 "dicas": ["ação concreta para ganhar views", "ação para inscritos", "ação de embalagem (título/thumb)"]}
Regras: 8 dobras, 4 nichos vizinhos, 3 a 5 dicas. Títulos no MESMO IDIOMA dos títulos do canal; o resto em português do Brasil.
Títulos com gancho e curiosidade, até ~70 caracteres. Sem promessas falsas nem nada contra as regras do YouTube."""]
    return "\n".join(out)

def _claude(prompt, modelo=MODELO):
    exe = shutil.which("claude.cmd") or shutil.which("claude") or "claude"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    r = subprocess.run([exe, "-p", "--model", modelo, "--output-format", "json", "--no-session-persistence",
                        "--system-prompt", "Você é um estrategista de canais do YouTube. Responde só JSON válido."],
                       input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=600,
                       creationflags=NOWIN, env=env, cwd=os.environ.get("TEMP", BASE))
    j = json.loads(r.stdout)
    txt = j.get("result") or ""
    m = re.search(r"\{.*\}", txt, re.S)
    if not m: raise RuntimeError("IA não devolveu JSON: " + txt[:200])
    return json.loads(m.group(0))

def gerar_dobra(c, concs, rx):
    d = _claude(_prompt(c, concs, rx))
    d["quando"] = agora(); d["modelo"] = MODELO
    with LOCK:
        ex = _load(EXTRAS, {})
        ex.setdefault("dobras", {})[c["id"]] = d
        _save(EXTRAS, ex)
    return d

def dobras_vencidas(payload, horas=DOBRA_HORAS):
    ex = _load(EXTRAS, {}).get("dobras", {})
    out = []
    for c in (payload or {}).get("canais", []):
        if len(c.get("videos") or []) < 3: continue
        q = (ex.get(c["id"]) or {}).get("quando")
        if not q or (datetime.now(timezone.utc) - datetime.fromisoformat(q)).total_seconds() > horas * 3600:
            out.append(c)
    return out

def concs_de(payload, cid):
    return [k for k in (payload or {}).get("concorrentes", []) if cid in (k.get("para") or [])]

def atualizar_raiox():
    rx = raiox()
    with LOCK:
        ex = _load(EXTRAS, {})
        if ex.get("raiox") != rx:
            ex["raiox"] = rx; _save(EXTRAS, ex); return True
    return False

def ler():
    return _load(EXTRAS, {})
