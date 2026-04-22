"""
╔══════════════════════════════════════════════════════════════════════════════╗
║          SHADOW SLAVE — PIPELINE AUTÔNOMO DE DIREÇÃO DE ARTE                ║
║   Integração: Ollama (llama3.1) + ComfyUI | Gestão estrita de VRAM          ║
╚══════════════════════════════════════════════════════════════════════════════╝

Uso:
    python pipeline.py                    → processa todos os PDFs em /Volumes
    python pipeline.py --pdf "Vol1.pdf"   → processa um PDF específico
    python pipeline.py --start-chapter 5  → começa a partir do capítulo 5
"""

import argparse
import base64
import json
import logging
import os
import re
import shutil
import sys
import time
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from typing import Optional

# ─── Dependência opcional (instalar via pip) ─────────────────────────────────
try:
    import pdfplumber
except ImportError:
    print("[ERRO FATAL] Biblioteca 'pdfplumber' não encontrada.")
    print("  Execute: pip install pdfplumber")
    sys.exit(1)


# ══════════════════════════════════════════════════════════════════════════════
#  CONFIGURAÇÕES GLOBAIS
# ══════════════════════════════════════════════════════════════════════════════

BASE_DIR          = Path(r"D:\antigravity\ShadowSlave_IA")
VOLUMES_DIR       = BASE_DIR / "Volumes"
BIBLIA_DIR        = BASE_DIR / "Biblia"
IMAGENS_DIR       = BASE_DIR / "Imagens_Finais"
WORKFLOW_PATH     = BASE_DIR / "workflow_api.json"
PERSONAGENS_JSON  = BIBLIA_DIR / "personagens.json"

OLLAMA_URL        = "http://localhost:11434/api/generate"
OLLAMA_MODEL      = "llama3.1"

COMFYUI_URL       = "http://127.0.0.1:8000"
COMFYUI_PROMPT    = f"{COMFYUI_URL}/prompt"
COMFYUI_HISTORY   = f"{COMFYUI_URL}/history"
COMFYUI_OUTPUT = Path(r"C:\ComfyUI_INSTALLS\output")  # ← ajuste se necessário

POLL_INTERVAL     = 5      # segundos entre cada verificação de status no ComfyUI
POLL_TIMEOUT      = 600    # segundos máximos de espera por renderização (10 min)
OLLAMA_TIMEOUT    = 300    # segundos máximos para resposta do Ollama (5 min)

STYLE_STRING = (
    "(masterpiece, best quality:1.2), dark fantasy, grimdark aesthetic, "
    "highly detailed, intricate environment, cinematic lighting, heavy shadows, "
    "somber atmosphere, muted colors"
)

NEGATIVE_STYLE_STRING = (
    "(worst quality, low quality:1.4), (deformed, distorted, disfigured:1.3), "
    "poorly drawn, bad anatomy, wrong anatomy, extra limb, missing limb, "
    "floating limbs, (mutated hands and fingers:1.4), disconnected limbs, "
    "ugly, disgusting, blurry, amputation, watermark, text"
)

# Detecta linhas de marcador puro: "Chapter 1", "CHAPTER XII", "Cap. 5", etc.
# A linha deve começar com a keyword — evita falsos positivos no meio do texto.
CHAPTER_MARKER = re.compile(
    r"^(?:chapter|cap(?:í|i)tulo|cap\.?)\s+(\d+|[ivxlcdm]+|\w+)\s*$",
    re.IGNORECASE,
)

# Número de página isolado (linha a descartar como título)
PAGE_NUMBER = re.compile(r"^\d+$")


def _e_titulo(linha: str) -> bool:
    """Retorna True se a linha parece ser um título de capítulo."""
    s = linha.strip()
    if not s:
        return False
    if CHAPTER_MARKER.match(s):
        return False
    if PAGE_NUMBER.match(s):
        return False
    return True


# ══════════════════════════════════════════════════════════════════════════════
#  LOGGING
# ══════════════════════════════════════════════════════════════════════════════

def setup_logging() -> logging.Logger:
    log_format = "%(asctime)s  %(levelname)-8s  %(message)s"
    date_format = "%H:%M:%S"
    logging.basicConfig(
        level=logging.INFO,
        format=log_format,
        datefmt=date_format,
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(BASE_DIR / "pipeline.log", encoding="utf-8"),
        ],
    )
    return logging.getLogger("ShadowSlave")


log = setup_logging()


# ══════════════════════════════════════════════════════════════════════════════
#  UTILITÁRIOS HTTP (sem dependência de 'requests')
# ══════════════════════════════════════════════════════════════════════════════

def http_post(url: str, payload: dict, timeout: int = 60) -> dict:
    """POST JSON simples usando urllib (sem dependência extra)."""
    data = json.dumps(payload).encode("utf-8")
    req  = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_get(url: str, timeout: int = 30) -> dict:
    """GET JSON simples usando urllib."""
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ══════════════════════════════════════════════════════════════════════════════
#  1. LEITURA E PARSING DE PDF
# ══════════════════════════════════════════════════════════════════════════════

def extrair_capitulos_do_pdf(pdf_path: Path) -> list[dict]:
    """
    Lê um PDF e extrai somente capítulos que possuem TÍTULO.

    Estrutura esperada no PDF (padrão Shadow Slave):
        Chapter 12          ← marcador puro  (linha A)
        The Blind Spot      ← título          (linha B)
        [texto do capítulo]

    Lógica (lookahead de dois estágios):
      1. Coleta todas as linhas do PDF em ordem.
      2. Percorre as linhas:
         - Ao encontrar um marcador (linha A), avança pelas linhas vazias e
           verifica se a próxima linha não-vazia é um título válido (linha B).
         - Se sim  → capítulo COM título: registra e acumula texto.
         - Se não  → descarta silenciosamente (eco do Índice ou linha solta).
      3. Somente capítulos com título chegam ao pipeline.
    """
    log.info(f"📖  Abrindo PDF: {pdf_path.name}")
    capitulos: list[dict] = []
    numero_sequencial = 0

    # ── Passo 1: coleta todas as linhas do PDF ────────────────────────────────
    todas_linhas: list[str] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for pagina in pdf.pages:
                texto_pagina = pagina.extract_text() or ""
                todas_linhas.extend(texto_pagina.splitlines())
    except Exception as e:
        log.error(f"Erro ao ler PDF '{pdf_path.name}': {e}")
        return capitulos

    total = len(todas_linhas)

    # ── Passo 2: percorre com lookahead ──────────────────────────────────────
    capitulo_atual_titulo: Optional[str] = None
    texto_acumulado: list[str] = []

    def _fechar_capitulo():
        """Salva o capítulo em андamento na lista."""
        nonlocal capitulo_atual_titulo, texto_acumulado, numero_sequencial
        texto = "\n".join(texto_acumulado).strip()
        if capitulo_atual_titulo is not None and texto:
            capitulos.append({
                "numero": numero_sequencial,
                "titulo": capitulo_atual_titulo,
                "texto": texto,
            })
        capitulo_atual_titulo = None
        texto_acumulado = []

    i = 0
    while i < total:
        linha = todas_linhas[i]
        stripped = linha.strip()

        if CHAPTER_MARKER.match(stripped):
            # Lookahead: encontra a próxima linha não-vazia após o marcador
            j = i + 1
            while j < total and not todas_linhas[j].strip():
                j += 1

            proxima = todas_linhas[j].strip() if j < total else ""

            if _e_titulo(proxima):
                # ✅ Capítulo com título encontrado
                _fechar_capitulo()           # salva o anterior
                numero_sequencial += 1
                capitulo_atual_titulo = proxima
                log.info(
                    f"   ↳ Cap #{numero_sequencial:>3}: '{stripped}' — \"{proxima}\""
                )
                i = j + 1                    # pula marcador + título
                continue
            else:
                # ❌ Marcador sem título (Índice ou linha solta) → ignora
                log.debug(
                    f"   ⚠  Marcador sem título ignorado: '{stripped}' "
                    f"| próxima: '{proxima[:60]}'"
                )
                i += 1
                continue

        # Linha normal: acumula no capítulo atual (se já iniciado)
        if capitulo_atual_titulo is not None:
            texto_acumulado.append(linha)

        i += 1

    # Salva o último capítulo
    _fechar_capitulo()

    log.info(f"✅  {len(capitulos)} capítulo(s) COM TÍTULO extraído(s) de '{pdf_path.name}'")
    return capitulos


# ══════════════════════════════════════════════════════════════════════════════
#  2. TURNO DO DIRETOR — OLLAMA
# ══════════════════════════════════════════════════════════════════════════════

SYSTEM_PROMPT_DIRETOR = """\
You are the Art Director for a dark fantasy graphic novel adaptation of "Shadow Slave".
Given the chapter text below, you must extract the MOST dramatic scene and convert it into comma-separated tags for an image generator.

1. "cenario_tags": comma-separated tags for location, lighting, and atmosphere (e.g., dark ruined city, heavy fog, moonlight).
2. "acao_tags": comma-separated tags for the action or pose (e.g., dynamic pose, fighting, standing in shadows).
3. List every NAMED character present in that scene.
4. For each named character, determine:
   - "genero": Infer their gender based on the text (use ONLY "male", "female", or "creature/unknown").
   - Is this a NEW character? If yes, provide "atributos_base" (immutable physical traits) and "equipamento_atual" (current clothing/armor).
   - Is this a KNOWN character? If yes, provide updated "equipamento_atual" ONLY if it changed.

Return ONLY a valid JSON object with this exact structure (no markdown fences):
{
  "cenario_tags": "<tags>",
  "acao_tags": "<tags>",
  "novos_personagens": [
    {
      "nome": "<character name>",
      "genero": "<male | female | creature>",
      "atributos_base": "<comma-separated physical traits>",
      "equipamento_atual": "<comma-separated clothing/armor>"
    }
  ],
  "mudancas_equipamento": [
    {
      "nome": "<character name>",
      "equipamento_atual": "<comma-separated new clothing/armor>"
    }
  ],
  "personagens_na_cena": ["<name1>"]
}
"""


def chamar_ollama(texto_capitulo: str, personagens_conhecidos: list[str]) -> Optional[dict]:
    """
    Envia o texto do capítulo ao Ollama e retorna o JSON parseado.
    """
    conhecidos_str = (
        f"\nKnown characters already registered: {', '.join(personagens_conhecidos)}"
        if personagens_conhecidos
        else "\nNo characters have been registered yet."
    )

    prompt_completo = (
        f"{SYSTEM_PROMPT_DIRETOR}\n"
        f"{conhecidos_str}\n\n"
        f"--- CHAPTER TEXT ---\n{texto_capitulo}\n--- END ---\n\n"
        "Return ONLY the JSON:"
    )

    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt_completo,
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0.3,
            "num_predict": 2048,
        },
    }

    log.info("🧠  [OLLAMA] Enviando capítulo para análise do Diretor de Arte…")
    try:
        resposta = http_post(OLLAMA_URL, payload, timeout=OLLAMA_TIMEOUT)
        raw_text = resposta.get("response", "").strip()

        # Tenta extrair JSON mesmo que venha com texto extra
        json_match = re.search(r"\{.*\}", raw_text, re.DOTALL)
        if not json_match:
            log.error("Ollama não retornou JSON válido.")
            log.debug(f"Resposta bruta: {raw_text[:500]}")
            return None

        resultado = json.loads(json_match.group())
        log.info("✅  [OLLAMA] Análise de cena recebida com sucesso.")
        return resultado

    except urllib.error.URLError as e:
        log.error(f"[OLLAMA] Erro de conexão: {e}. Ollama está rodando na porta 11434?")
        return None
    except json.JSONDecodeError as e:
        log.error(f"[OLLAMA] Falha ao parsear JSON: {e}")
        return None
    except Exception as e:
        log.error(f"[OLLAMA] Erro inesperado: {e}")
        return None


def limpar_vram_ollama():
    """
    Descarrega o modelo da VRAM enviando keep_alive=0.
    """
    log.info("🧹  [OLLAMA] Limpando VRAM — descarregando modelo…")
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": "",
        "keep_alive": 0,
    }
    try:
        http_post(OLLAMA_URL, payload, timeout=30)
        log.info("✅  [OLLAMA] VRAM liberada com sucesso.")
    except Exception as e:
        log.warning(f"[OLLAMA] Não foi possível confirmar limpeza de VRAM: {e}")


# ══════════════════════════════════════════════════════════════════════════════
#  3. GESTÃO DE ESTADO — personagens.json
# ══════════════════════════════════════════════════════════════════════════════

def carregar_personagens() -> dict:
    """Carrega o JSON de personagens (cria vazio se não existir)."""
    if not PERSONAGENS_JSON.exists():
        log.info("📚  Bíblia de personagens não encontrada — criando nova.")
        BIBLIA_DIR.mkdir(parents=True, exist_ok=True)
        salvar_personagens({})
        return {}
    try:
        with open(PERSONAGENS_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log.error(f"Erro ao carregar personagens.json: {e}")
        return {}


def salvar_personagens(personagens: dict):
    """Persiste o dicionário de personagens no disco."""
    try:
        BIBLIA_DIR.mkdir(parents=True, exist_ok=True)
        with open(PERSONAGENS_JSON, "w", encoding="utf-8") as f:
            json.dump(personagens, f, indent=2, ensure_ascii=False)
    except Exception as e:
        log.error(f"Erro ao salvar personagens.json: {e}")


def atualizar_biblia(analise: dict, personagens: dict) -> dict:
    # Registra novos personagens
    for novo in analise.get("novos_personagens", []):
        nome = novo.get("nome", "").strip()
        if not nome:
            continue
        if nome not in personagens:
            personagens[nome] = {
                "genero": novo.get("genero", "unknown"), # <-- Adicionamos isso aqui
                "atributos_base": novo.get("atributos_base", ""),
                "equipamento_atual": novo.get("equipamento_atual", ""),
            }
            log.info(f"📝  [BÍBLIA] Novo personagem cadastrado: '{nome}' ({personagens[nome]['genero']})")
        else:
            log.info(f"ℹ️   [BÍBLIA] '{nome}' já cadastrado — ignorando novo registro.")

    # Atualiza equipamentos de personagens existentes
    for mudanca in analise.get("mudancas_equipamento", []):
        nome = mudanca.get("nome", "").strip()
        if not nome:
            continue
        if nome in personagens:
            personagens[nome]["equipamento_atual"] = mudanca.get("equipamento_atual", "")
            log.info(f"🔄  [BÍBLIA] Equipamento atualizado: '{nome}'")
        else:
            log.warning(f"[BÍBLIA] Mudança de equipamento para '{nome}' mas personagem não cadastrado.")

    return personagens

    # Atualiza equipamentos de personagens existentes
    for mudanca in analise.get("mudancas_equipamento", []):
        nome = mudanca.get("nome", "").strip()
        if not nome:
            continue
        if nome in personagens:
            personagens[nome]["equipamento_atual"] = mudanca.get("equipamento_atual", "")
            log.info(f"🔄  [BÍBLIA] Equipamento atualizado: '{nome}'")
        else:
            log.warning(f"[BÍBLIA] Mudança de equipamento para '{nome}' mas personagem não cadastrado.")

    return personagens


# ══════════════════════════════════════════════════════════════════════════════
#  4. MONTADOR DE PROMPT
# ══════════════════════════════════════════════════════════════════════════════

def montar_prompt_imagem(analise: dict, personagens: dict) -> str:
    """
    Combina a cena do Ollama + dados de personagens do JSON + string de estilo.
    """
    cenario = analise.get("cenario_tags", "dark fantasy setting")
    acao = analise.get("acao_tags", "dramatic scene")
    personagens_na_cena = analise.get("personagens_na_cena", [])

    partes_personagens: list[str] = []
    for nome in personagens_na_cena:
        dados = personagens.get(nome)
        if dados:
            # Converte o gênero para as tags fortes do Stable Diffusion
            gen_raw = dados.get("genero", "").lower()
            gen_tag = ""
            if "female" in gen_raw:
                gen_tag = "1girl, woman, "
            elif "male" in gen_raw:
                gen_tag = "1boy, man, "
            elif "creature" in gen_raw or "monster" in gen_raw:
                gen_tag = "monster, creature, "

            desc = (
                f"{nome}, {gen_tag}{dados.get('atributos_base', '')}, "
                f"wearing {dados.get('equipamento_atual', '')}"
            )
            partes_personagens.append(desc)

    prompt_personagens = ", ".join(partes_personagens)

    # Note que agora também passamos as tags separadas em vez do parágrafo gigante
    prompt_final = f"{STYLE_STRING}, {cenario}, {acao}, {prompt_personagens}".strip()
    
    log.info(f"🎨  Prompt montado ({len(prompt_final)} chars)")
    log.debug(f"Prompt: {prompt_final[:200]}…")
    return prompt_final

def encontrar_no_prompt_negativo(workflow: dict) -> Optional[str]:
    """Tenta localizar o nó de texto NEGATIVO no workflow."""
    for node_id, node in workflow.items():
        meta = node.get("_meta", {})
        title = meta.get("title", "").lower()
        if "negative" in title:
            return node_id

    # Fallback: pega o CLIPTextEncode que NÃO é o positivo
    clip_nodes = [
        nid for nid, n in workflow.items()
        if n.get("class_type") == "CLIPTextEncode"
    ]
    if len(clip_nodes) >= 2:
        positivo_id = encontrar_no_prompt_positivo(workflow)
        for nid in clip_nodes:
            if nid != positivo_id:
                return nid
    return None

def injetar_prompt_no_workflow(workflow: dict, prompt_texto: str) -> dict:
    """Injeta o prompt positivo e o negativo no workflow."""
    node_pos_id = encontrar_no_prompt_positivo(workflow)
    if node_pos_id:
        workflow[node_pos_id]["inputs"]["text"] = prompt_texto
        log.info(f"💉  [COMFYUI] Prompt Positivo injetado no nó '{node_pos_id}'.")
    else:
        log.error("[COMFYUI] Nó de prompt positivo não localizado.")

    node_neg_id = encontrar_no_prompt_negativo(workflow)
    if node_neg_id:
        workflow[node_neg_id]["inputs"]["text"] = NEGATIVE_STYLE_STRING
        log.info(f"💉  [COMFYUI] Prompt Negativo injetado no nó '{node_neg_id}'.")
    else:
        log.warning("[COMFYUI] Nó de prompt negativo não localizado. Imagem pode perder qualidade.")

    return workflow


# ══════════════════════════════════════════════════════════════════════════════
#  5. TURNO DO ARTISTA — COMFYUI
# ══════════════════════════════════════════════════════════════════════════════

def carregar_workflow() -> Optional[dict]:
    """Lê o workflow_api.json do disco."""
    if not WORKFLOW_PATH.exists():
        log.error(f"[COMFYUI] workflow_api.json não encontrado em: {WORKFLOW_PATH}")
        return None
    try:
        with open(WORKFLOW_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log.error(f"[COMFYUI] Erro ao carregar workflow: {e}")
        return None


def encontrar_no_prompt_positivo(workflow: dict) -> Optional[str]:
    """
    Tenta localizar o nó de texto POSITIVO no workflow.
    Estratégia 1: procura nó com meta 'positive' ou title contendo 'positive'.
    Estratégia 2: procura o primeiro CLIPTextEncode conectado a 'positive'.
    Estratégia 3: pega o primeiro CLIPTextEncode disponível.
    """
    # Estratégia 1: metadata title
    for node_id, node in workflow.items():
        meta  = node.get("_meta", {})
        title = meta.get("title", "").lower()
        if "positive" in title:
            return node_id

    # Estratégia 2: classe CLIPTextEncode com inputs.text
    clip_nodes = [
        nid for nid, n in workflow.items()
        if n.get("class_type") == "CLIPTextEncode" and "text" in n.get("inputs", {})
    ]

    if len(clip_nodes) == 1:
        return clip_nodes[0]

    if len(clip_nodes) >= 2:
        # Heurística: o positivo geralmente tem texto maior / aparece primeiro
        # Retorna o primeiro encontrado — o usuário pode ajustar se necessário
        log.warning(
            f"[COMFYUI] Múltiplos CLIPTextEncode encontrados ({clip_nodes}). "
            f"Usando o nó '{clip_nodes[0]}'. Ajuste 'encontrar_no_prompt_positivo' se errado."
        )
        return clip_nodes[0]

    log.error("[COMFYUI] Nenhum nó CLIPTextEncode encontrado no workflow.")
    return None


def injetar_prompt_no_workflow(workflow: dict, prompt_texto: str) -> dict:
    """Injeta o prompt no nó positivo do workflow."""
    node_id = encontrar_no_prompt_positivo(workflow)
    if node_id is None:
        log.error("[COMFYUI] Não foi possível injetar prompt — nó não localizado.")
        return workflow

    workflow[node_id]["inputs"]["text"] = prompt_texto
    log.info(f"💉  [COMFYUI] Prompt injetado no nó '{node_id}'.")
    return workflow


def enviar_para_comfyui(workflow: dict) -> Optional[str]:
    """
    Envia o workflow preenchido ao ComfyUI e retorna o prompt_id.
    """
    payload = {"prompt": workflow}
    log.info("🖼️   [COMFYUI] Enviando workflow para renderização…")
    try:
        resposta = http_post(COMFYUI_PROMPT, payload, timeout=60)
        prompt_id = resposta.get("prompt_id")
        if prompt_id:
            log.info(f"✅  [COMFYUI] Workflow aceito — prompt_id: {prompt_id}")
        else:
            log.error(f"[COMFYUI] Resposta inesperada: {resposta}")
        return prompt_id
    except urllib.error.URLError as e:
        log.error(f"[COMFYUI] Erro de conexão: {e}. ComfyUI está rodando na porta 8188?")
        return None
    except Exception as e:
        log.error(f"[COMFYUI] Erro inesperado ao enviar workflow: {e}")
        return None


def aguardar_renderizacao(prompt_id: str) -> Optional[list[str]]:
    """
    Faz polling em /history/{prompt_id} até a imagem ficar pronta.
    Retorna lista de caminhos de arquivo gerados, ou None em timeout.
    """
    log.info(f"⏳  [COMFYUI] Aguardando renderização (timeout: {POLL_TIMEOUT}s)…")
    inicio = time.time()

    while True:
        elapsed = time.time() - inicio
        if elapsed > POLL_TIMEOUT:
            log.error(f"[COMFYUI] Timeout após {POLL_TIMEOUT}s aguardando renderização.")
            return None

        time.sleep(POLL_INTERVAL)

        try:
            historico = http_get(f"{COMFYUI_HISTORY}/{prompt_id}", timeout=15)
        except Exception as e:
            log.warning(f"[COMFYUI] Erro ao consultar histórico: {e} — tentando novamente…")
            continue

        entrada = historico.get(prompt_id)
        if not entrada:
            log.debug(f"[COMFYUI] Ainda processando… ({elapsed:.0f}s)")
            continue

        # Extrai nomes de arquivo dos outputs
        outputs = entrada.get("outputs", {})
        arquivos: list[str] = []
        for node_output in outputs.values():
            for img in node_output.get("images", []):
                nome  = img.get("filename", "")
                subdir = img.get("subfolder", "")
                arquivos.append(str(Path(COMFYUI_OUTPUT) / subdir / nome))

        if arquivos:
            log.info(f"✅  [COMFYUI] Renderização concluída em {elapsed:.0f}s — {len(arquivos)} imagem(ns).")
            return arquivos

        log.debug(f"[COMFYUI] Nenhuma imagem no output ainda… ({elapsed:.0f}s)")


def salvar_imagens(arquivos: list[str], numero_capitulo: int):
    """Move as imagens geradas para Imagens_Finais/Capitulo_X/."""
    destino_dir = IMAGENS_DIR / f"Capitulo_{numero_capitulo:03d}"
    destino_dir.mkdir(parents=True, exist_ok=True)

    for i, origem_str in enumerate(arquivos):
        origem = Path(origem_str)
        sufixo = f"_part{i}" if i > 0 else ""
        destino = destino_dir / f"cena{sufixo}.png"

        try:
            if origem.exists():
                shutil.move(str(origem), str(destino))
                log.info(f"💾  Imagem salva em: {destino}")
            else:
                log.warning(f"[IMAGEM] Arquivo não encontrado para mover: {origem}")
        except Exception as e:
            log.error(f"[IMAGEM] Erro ao mover '{origem}' → '{destino}': {e}")


# ══════════════════════════════════════════════════════════════════════════════
#  LOOP PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════

def garantir_estrutura_de_diretorios():
    """Cria as pastas necessárias se não existirem."""
    for d in [VOLUMES_DIR, BIBLIA_DIR, IMAGENS_DIR]:
        d.mkdir(parents=True, exist_ok=True)
    log.info("📁  Estrutura de diretórios verificada/criada.")


def processar_capitulo(capitulo: dict, personagens: dict, pdf_nome: str) -> dict:
    """
    Executa o pipeline completo para um único capítulo.
    Retorna o dicionário de personagens atualizado.
    """
    num    = capitulo["numero"]
    titulo = capitulo.get("titulo", "")
    texto  = capitulo["texto"]
    conhecidos = list(personagens.keys())

    log.info(f"{'='*70}")
    log.info(f"📚  Capítulo #{num}: \"{titulo}\"  |  PDF: {pdf_nome}")
    log.info(f"{'='*70}")

    # ── PASSO 2: Ollama ──────────────────────────────────────────────────────
    analise = chamar_ollama(texto, conhecidos)
    limpar_vram_ollama()   # Libera VRAM antes de qualquer geração de imagem

    if analise is None:
        log.warning(f"[Cap {num}] Ollama falhou — pulando geração de imagem.")
        return personagens

    # ── PASSO 3: Bíblia ──────────────────────────────────────────────────────
    personagens = atualizar_biblia(analise, personagens)
    salvar_personagens(personagens)

    # ── PASSO 4: Montagem do prompt ──────────────────────────────────────────
    prompt_imagem = montar_prompt_imagem(analise, personagens)

    # ── PASSO 5: ComfyUI ─────────────────────────────────────────────────────
    log.info(f"🎨  [RENDERIZANDO] Capítulo #{num}…")
    workflow = carregar_workflow()
    if workflow is None:
        log.warning(f"[Cap {num}] Workflow não carregado — pulando renderização.")
        return personagens

    workflow = injetar_prompt_no_workflow(workflow, prompt_imagem)
    prompt_id = enviar_para_comfyui(workflow)

    if prompt_id:
        arquivos = aguardar_renderizacao(prompt_id)
        if arquivos:
            salvar_imagens(arquivos, num)
        else:
            log.error(f"[Cap {num}] Renderização falhou ou timeout.")
    else:
        log.error(f"[Cap {num}] ComfyUI não aceitou o workflow.")

    return personagens


def main():
    parser = argparse.ArgumentParser(
        description="Pipeline autônomo de Direção de Arte — Shadow Slave"
    )
    parser.add_argument(
        "--pdf",
        type=str,
        default=None,
        help="Nome de um PDF específico em /Volumes para processar (ex: Vol1.pdf)",
    )
    parser.add_argument(
        "--start-chapter",
        type=int,
        default=1,
        metavar="N",
        help="Número do capítulo a partir do qual iniciar (default: 1)",
    )
    args = parser.parse_args()

    log.info("🚀  Shadow Slave — Pipeline de Direção de Arte iniciado.")
    garantir_estrutura_de_diretorios()

    # Seleciona PDFs a processar
    if args.pdf:
        pdfs = [VOLUMES_DIR / args.pdf]
        if not pdfs[0].exists():
            log.error(f"PDF não encontrado: {pdfs[0]}")
            sys.exit(1)
    else:
        pdfs = sorted(VOLUMES_DIR.glob("*.pdf"))
        if not pdfs:
            log.error(f"Nenhum PDF encontrado em: {VOLUMES_DIR}")
            sys.exit(1)

    log.info(f"📦  {len(pdfs)} PDF(s) para processar: {[p.name for p in pdfs]}")

    personagens = carregar_personagens()

    for pdf_path in pdfs:
        capitulos = extrair_capitulos_do_pdf(pdf_path)
        if not capitulos:
            log.warning(f"Nenhum capítulo extraído de '{pdf_path.name}' — verifique o formato.")
            continue

        for cap in capitulos:
            if cap["numero"] < args.start_chapter:
                log.info(f"⏩  Pulando capítulo #{cap['numero']} (anterior ao start-chapter).")
                continue

            personagens = processar_capitulo(cap, personagens, pdf_path.name)

    log.info("🏁  Pipeline concluído!")
    log.info(f"   Personagens cadastrados: {len(personagens)}")
    log.info(f"   Imagens em: {IMAGENS_DIR}")
    log.info(f"   Bíblia em:  {PERSONAGENS_JSON}")


if __name__ == "__main__":
    main()
