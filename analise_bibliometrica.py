#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Análise bibliométrica para exportar redes ao VOSviewer
======================================================

Processa uma base exportada do Scopus / Web of Science (formato CSV do Scopus,
com as colunas "Authors", "Author full names", "Author(s) ID", "Title", "Year",
"References", "Author Keywords", "Cited by", "DOI" e "Source") e constrói quatro redes:

  1. Acoplamento bibliográfico de documentos (mínimo de N referências em comum; padrão 5)
  2. Citação entre documentos da base
  3. Co-ocorrência de palavras-chave
  4. Coautoria entre autores

Ferramentas:
  * pandas   -> tratamento e estruturação dos dados
  * NetworkX -> construção das redes, Louvain (clusters) e Kamada-Kawai (layout)

Saídas de cada rede (uma pasta por rede):
  * vosviewer_map.txt      -> map file do VOSviewer (id, label, x, y, cluster, pesos, scores)
  * vosviewer_network.txt  -> network file do VOSviewer (id1, id2, força da ligação)
  * nos.csv / arestas.csv  -> tabelas completas (abrem no Excel)
  * clusters.csv           -> resumo dos clusters com os principais itens
  * rede.graphml           -> grafo completo (Gephi, Cytoscape, etc.)
  * rede.png               -> prévia da rede

Uso:
    python analise_bibliometrica.py base_focal_artigos.csv --saida resultados

    # mudando os cortes:
    python analise_bibliometrica.py base.csv --min-refs 5 --min-ocorrencias 5 --min-docs-autor 2

Requisitos: Python 3.9+, pandas, networkx >= 3.0, scipy, matplotlib
    pip install pandas networkx scipy matplotlib
"""

import argparse
import html
import math
import re
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import networkx as nx
from networkx.algorithms.community import louvain_communities


# =============================================================================
# 0. CONFIGURAÇÃO (todos os valores podem ser trocados pela linha de comando)
# =============================================================================
CONFIG = {
    # 1. Acoplamento bibliográfico
    "MIN_REFS_ACOPLAMENTO": 5,        # nº mínimo de referências em comum entre dois documentos
    # 2. Citação de documentos
    "MIN_CITACOES_GLOBAIS": 0,        # nº mínimo de citações ("Cited by") para o documento entrar
    # 3. Co-ocorrência de palavras-chave
    "CAMPO_PALAVRAS": "Author Keywords",  # ou "Index Keywords"
    "MIN_OCORRENCIAS_PALAVRA": 5,     # nº mínimo de documentos em que a palavra aparece
    "TESAURO": None,                  # arquivo de tesauro no formato do VOSviewer (label<TAB>replace by)
    "UNIFICAR_VARIANTES": True,       # junta 'eu-ets'/'eu ets' e singular/plural automaticamente
    # 4. Coautoria
    "MIN_DOCS_AUTOR": 2,              # nº mínimo de documentos do autor
    "MAX_AUTORES_POR_DOC": 25,        # ignora documentos com mais autores que isso (padrão do VOSviewer)
    # Rede (todas)
    "APENAS_MAIOR_COMPONENTE": False, # True = mantém só o maior conjunto conectado (como o VOSviewer)
    "RESOLUCAO_LOUVAIN": 1.0,         # >1 gera mais clusters, <1 gera menos clusters
    "SEMENTE": 42,                    # garante resultados reproduzíveis
    "GERAR_FIGURAS": True,
    "ROTULOS_NA_FIGURA": 30,          # nº de nós com rótulo na figura PNG
}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# =============================================================================
# 1. NORMALIZAÇÃO DE TEXTO
# =============================================================================
def ascii_minusculo(texto):
    """Remove acentos e coloca em minúsculas."""
    return unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode().lower()


def chave_sobrenome(nome):
    """'Aatola P.' / 'Acar S' / 'van der Linde C.' -> 'aatola' / 'acar' / 'vanderlinde'."""
    nome = re.sub(r"[^a-z\- ']", " ", ascii_minusculo(nome))
    partes = nome.split()
    if not partes:
        return ""
    while len(partes) > 1 and len(partes[-1]) <= 3:  # descarta as iniciais
        partes = partes[:-1]
    return re.sub(r"[^a-z]", "", "".join(partes))


def chave_titulo(titulo, n=50):
    """Título até a primeira ', ' (como aparece nas referências do Scopus), só letras e números."""
    titulo = str(titulo).split(", ")[0]
    return re.sub(r"[^a-z0-9]", "", ascii_minusculo(titulo))[:n]


def limpar_rotulo(texto):
    """Remove tabulações e quebras de linha (que quebram os arquivos do VOSviewer)."""
    return re.sub(r"[\t\r\n]+", " ", str(texto)).strip()


# =============================================================================
# 2. LEITURA DA BASE E DAS REFERÊNCIAS
# =============================================================================
SEGMENTO_AUTOR = re.compile(r"^[^\W\d_][\w'’\-\. ]{0,60}\s(?:[A-Z]\.?-?)+\.?$")
ANO_NO_FIM = re.compile(r"\((\d{4})\)\s*$")


def separar_refs_scopus(texto):
    """
    No Scopus, referências E autores dentro de cada referência são separados por '; '.
    Junta os pedaços: segmentos que são só um nome de autor ('Wang J.') pertencem à
    referência seguinte; pedaços em minúsculas depois de uma referência sem ano final
    são continuação de um título que tinha ';'.
    """
    refs, autores_pendentes = [], []
    for seg in texto.split("; "):
        seg = seg.strip()
        if not seg:
            continue
        if "," not in seg and SEGMENTO_AUTOR.match(seg):
            autores_pendentes.append(seg)
        elif (not autores_pendentes and refs and seg[:1].islower()
              and not ANO_NO_FIM.search(refs[-1])):
            refs[-1] = refs[-1] + "; " + seg
        else:
            refs.append("; ".join(autores_pendentes + [seg]))
            autores_pendentes = []
    if autores_pendentes:
        refs.append("; ".join(autores_pendentes))
    return refs


def ler_ref_scopus(ref):
    m = ANO_NO_FIM.search(ref)
    ano = m.group(1) if m else ""
    primeiro_autor = re.split(r"[;,]", ref, maxsplit=1)[0]
    fim_autores = ref.find(", ")
    resto = ref[fim_autores + 2:] if fim_autores >= 0 else ref
    titulo = resto.split(", ")[0]
    p = re.search(r"pp\. ?(\d+)", ref)
    return {"sobrenome": chave_sobrenome(primeiro_autor), "ano": ano,
            "titulo_chave": chave_titulo(titulo), "pagina": p.group(1) if p else "",
            "doi": "", "texto": ref}


def ler_ref_wos(ref):
    partes = [p.strip() for p in ref.split(",")]
    ano = partes[1] if len(partes) > 1 and re.fullmatch(r"\d{4}", partes[1]) else ""
    pagina = next((p[1:] for p in partes if re.fullmatch(r"P\d+", p)), "")
    d = re.search(r"DOI (10\.\S+)", ref)
    return {"sobrenome": chave_sobrenome(partes[0] if partes else ""), "ano": ano,
            "titulo_chave": "", "pagina": pagina,
            "doi": d.group(1).lower().rstrip(".;") if d else "",
            "fonte": re.sub(r"[^a-z]", "", ascii_minusculo(partes[2]))[:20] if len(partes) > 2 else "",
            "texto": ref}


def carregar_base(caminho):
    df = pd.read_csv(caminho, dtype=str, encoding="utf-8-sig").fillna("")
    df = df.reset_index(drop=True)
    df["doc_id"] = np.arange(len(df))
    df["ano"] = pd.to_numeric(df["Year"], errors="coerce")
    df["citacoes_globais"] = pd.to_numeric(df["Cited by"], errors="coerce").fillna(0).astype(int)
    df["doi_norm"] = df["DOI"].str.strip().str.lower()
    df["primeiro_autor"] = df["Authors"].str.split(";").str[0].str.strip()
    df["sobrenome_chave"] = df["primeiro_autor"].map(chave_sobrenome)
    df["titulo_chave"] = df["Title"].map(chave_titulo)

    # rótulo no estilo do VOSviewer: "Sobrenome (Ano)", com a, b, c... para repetidos
    base = df["primeiro_autor"].str.replace(r"\s+[A-Z][A-Z.\-\s]*$", "", regex=True)
    base = base.where(base != "", "[sem autor]") + " (" + df["Year"] + ")"
    ordem = df.groupby(base).cumcount()
    repetido = base.map(base.value_counts()) > 1
    sufixo = ordem.map(lambda i: "abcdefghijklmnopqrstuvwxyz"[i % 26])
    df["rotulo"] = np.where(repetido, base.str[:-1] + sufixo + ")", base)
    return df


def estruturar_referencias(df):
    """
    Devolve uma tabela longa (uma linha por documento x referência) com uma chave
    única por obra citada: 'sobrenome|ano|título'. As referências do Web of Science
    (sem título) são associadas à chave do Scopus pelo trio sobrenome+ano+página.
    """
    linhas = []
    pagina_para_chave = defaultdict(Counter)

    scopus = df[(df["Source"] == "Scopus") & (df["References"] != "")]
    for doc_id, texto in zip(scopus["doc_id"], scopus["References"]):
        for ref in separar_refs_scopus(texto):
            r = ler_ref_scopus(ref)
            if not r["sobrenome"] or not r["titulo_chave"]:
                continue
            r["ref_chave"] = f'{r["sobrenome"]}|{r["ano"]}|{r["titulo_chave"]}'
            r["doc_id"], r["origem"] = doc_id, "Scopus"
            linhas.append(r)
            if r["pagina"] and r["ano"]:
                pagina_para_chave[(r["sobrenome"], r["ano"], r["pagina"])][r["ref_chave"]] += 1

    outros = df[(df["Source"] != "Scopus") & (df["References"] != "")]
    for doc_id, texto in zip(outros["doc_id"], outros["References"]):
        for ref in texto.split("; "):
            if not ref.strip():
                continue
            r = ler_ref_wos(ref)
            if not r["sobrenome"]:
                continue
            candidatos = pagina_para_chave.get((r["sobrenome"], r["ano"], r["pagina"])) if r["pagina"] else None
            if candidatos:
                r["ref_chave"] = candidatos.most_common(1)[0][0]
                r["titulo_chave"] = r["ref_chave"].split("|", 2)[2]
                r["origem"] = "WoS (associada ao Scopus)"
            else:
                r["ref_chave"] = f'WOS:{r["sobrenome"]}|{r["ano"]}|{r["pagina"] or r.pop("fonte", "")}'
                r["origem"] = "WoS"
            r.pop("fonte", None)
            r["doc_id"] = doc_id
            linhas.append(r)

    refs = pd.DataFrame(linhas)
    refs = refs.drop_duplicates(["doc_id", "ref_chave"]).reset_index(drop=True)
    return refs


def estruturar_autores(df):
    """
    Tabela longa documento x autor. Identificador = Scopus Author ID; para registros
    sem ID (WoS/JSTOR), o nome curto é associado ao ID do Scopus quando o nome é único.
    """
    linhas, nome_para_id, rotulos = [], defaultdict(set), {}
    pendentes = []
    for doc_id, aut, ids_txt, completos_txt in zip(df["doc_id"], df["Authors"],
                                                   df["Author(s) ID"], df["Author full names"]):
        curtos = [a.strip() for a in aut.split(";") if a.strip()]
        ids = [a.strip() for a in ids_txt.split(";") if a.strip()]
        completos = [re.sub(r"\s*\(\d+\)$", "", a.strip()) for a in completos_txt.split(";")]
        if curtos and len(ids) == len(curtos):
            if len(completos) != len(curtos):
                completos = curtos
            for a_id, curto, completo in zip(ids, curtos, completos):
                linhas.append((doc_id, a_id))
                rotulos.setdefault(a_id, completo or curto)
                nome_para_id[ascii_minusculo(curto).replace(".", "").replace(" ", "")].add(a_id)
        elif curtos:
            pendentes.append((doc_id, curtos))
    for doc_id, curtos in pendentes:
        for curto in curtos:
            chave = ascii_minusculo(curto).replace(".", "").replace(" ", "")
            cand = nome_para_id.get(chave)
            a_id = next(iter(cand)) if cand and len(cand) == 1 else "nome:" + chave
            rotulos.setdefault(a_id, curto)
            linhas.append((doc_id, a_id))
    autores = pd.DataFrame(linhas, columns=["doc_id", "autor_id"]).drop_duplicates()
    autores["autor"] = autores["autor_id"].map(rotulos)
    return autores


def normalizar_palavra(p):
    p = re.sub(r"<[^>]+>", "", str(p))                 # remove HTML (ex.: CO<sub>2</sub>)
    p = ascii_minusculo(p).strip().strip("\"'.,")
    p = p.replace("&", " and ")
    p = re.sub(r"\s*-\s*", "-", p)
    return re.sub(r"\s+", " ", p).strip()


def chave_variante(p):
    """Chave que junta variantes triviais: hífen/espaço e plural em 's' de cada termo."""
    termos = re.split(r"[\s\-]+", p)
    return " ".join(t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t
                    for t in termos)


def estruturar_palavras(df, campo, tesauro=None, unificar=True, arquivo_mapa=None):
    mapa = {}
    if tesauro:
        t = pd.read_csv(tesauro, sep="\t", dtype=str, encoding="utf-8-sig").fillna("")
        mapa = {normalizar_palavra(a): normalizar_palavra(b) for a, b in zip(t.iloc[:, 0], t.iloc[:, 1])}
    pal = df[["doc_id", campo]].rename(columns={campo: "palavra"})
    pal = pal.assign(palavra=pal["palavra"].str.split(";")).explode("palavra")
    pal["palavra"] = pal["palavra"].fillna("").map(normalizar_palavra)
    if mapa:
        pal["palavra"] = pal["palavra"].map(lambda p: mapa.get(p, p))
    pal = pal[pal["palavra"] != ""]
    if unificar:
        # cada grupo de variantes passa a usar a forma mais frequente
        freq = pal.groupby("palavra")["doc_id"].nunique().reset_index(name="n")
        freq["grupo"] = freq["palavra"].map(chave_variante)
        freq = freq.sort_values(["grupo", "n", "palavra"], ascending=[True, False, True])
        freq["forma"] = freq.groupby("grupo")["palavra"].transform("first")
        trocas = freq[freq["palavra"] != freq["forma"]]
        if arquivo_mapa is not None:
            # salvo no formato de tesauro do VOSviewer, para revisar e reaproveitar
            trocas[["palavra", "forma"]].rename(columns={"palavra": "label", "forma": "replace by"}).to_csv(
                arquivo_mapa, sep="\t", index=False, encoding="utf-8")
        pal["palavra"] = pal["palavra"].map(dict(zip(trocas["palavra"], trocas["forma"]))).fillna(pal["palavra"])
    return pal.drop_duplicates()


# =============================================================================
# 3. CONSTRUÇÃO DAS QUATRO REDES (tabelas de nós e arestas em pandas)
# =============================================================================
def pares_por_item(longa, col_no, col_item):
    """Auto-junção: conta, para cada par de nós, quantos itens eles têm em comum."""
    x = longa[[col_no, col_item]].drop_duplicates()
    pares = x.merge(x, on=col_item)
    pares = pares[pares[f"{col_no}_x"] < pares[f"{col_no}_y"]]
    arestas = (pares.groupby([f"{col_no}_x", f"{col_no}_y"]).size()
               .reset_index(name="peso")
               .rename(columns={f"{col_no}_x": "origem", f"{col_no}_y": "destino"}))
    return arestas


def descricao_doc(df):
    return ("<b>" + df["Title"].map(html.escape) + "</b><br>" + df["Authors"].map(html.escape)
            + "<br>" + df["Source title"].map(html.escape) + " (" + df["Year"] + ")"
            + np.where(df["DOI"] != "", "<br>DOI: " + df["DOI"], ""))


def rede_acoplamento(df, refs, cfg):
    arestas = pares_por_item(refs, "doc_id", "ref_chave")
    arestas = arestas[arestas["peso"] >= cfg["MIN_REFS_ACOPLAMENTO"]].reset_index(drop=True)
    ids = pd.unique(arestas[["origem", "destino"]].values.ravel())
    n_refs = refs.groupby("doc_id").size()
    nos = df[df["doc_id"].isin(ids)].copy()
    nos = pd.DataFrame({
        "no": nos["doc_id"], "label": nos["rotulo"], "titulo": nos["Title"],
        "ano": nos["ano"], "citacoes_globais": nos["citacoes_globais"],
        "n_referencias": nos["doc_id"].map(n_refs).fillna(0).astype(int),
        "doi": nos["DOI"], "description": descricao_doc(nos),
    })
    pesos = {"Citations": "citacoes_globais"}
    scores = {"Pub. year": "ano", "Citations": "citacoes_globais"}
    return nos, arestas, pesos, scores, "tls"


def rede_citacao(df, refs, cfg):
    """Liga documento A -> B quando uma referência de A corresponde a B (DOI, título ou página)."""
    por_titulo = defaultdict(list)
    for d, s, t, a in zip(df["doc_id"], df["sobrenome_chave"], df["titulo_chave"], df["ano"]):
        if s and len(t) >= 8:
            por_titulo[(s, t)].append((d, a))
    por_doi = {d: i for i, d in zip(df["doc_id"], df["doi_norm"]) if d}
    por_pagina = {}
    for d, s, a, p in zip(df["doc_id"], df["sobrenome_chave"], df["Year"], df["Page start"]):
        if s and a and p:
            por_pagina[(s, a, p)] = d

    ligacoes = []
    anos_ref = pd.to_numeric(refs["ano"], errors="coerce")
    for citante, s, a, ano_ref, t, p, doi in zip(refs["doc_id"], refs["sobrenome"], refs["ano"], anos_ref,
                                                  refs["titulo_chave"], refs["pagina"], refs["doi"]):
        alvo = None
        if doi and doi in por_doi:
            alvo = por_doi[doi]
        elif t and (s, t) in por_titulo:
            for d, ano_doc in por_titulo[(s, t)]:
                if pd.isna(ano_ref) or pd.isna(ano_doc) or abs(ano_ref - ano_doc) <= 1:
                    alvo = d
                    break
        elif p and (s, a, p) in por_pagina:
            alvo = por_pagina[(s, a, p)]
        if alvo is not None and alvo != citante:
            ligacoes.append((citante, alvo))

    cit = pd.DataFrame(ligacoes, columns=["citante", "citado"]).drop_duplicates()
    elegiveis = set(df.loc[df["citacoes_globais"] >= cfg["MIN_CITACOES_GLOBAIS"], "doc_id"])
    cit = cit[cit["citante"].isin(elegiveis) & cit["citado"].isin(elegiveis)]
    locais = cit.groupby("citado").size()

    arestas = cit.rename(columns={"citante": "origem", "citado": "destino"}).assign(peso=1)
    ids = pd.unique(arestas[["origem", "destino"]].values.ravel())
    nos = df[df["doc_id"].isin(ids)].copy()
    nos = pd.DataFrame({
        "no": nos["doc_id"], "label": nos["rotulo"], "titulo": nos["Title"],
        "ano": nos["ano"], "citacoes_globais": nos["citacoes_globais"],
        "citacoes_locais": nos["doc_id"].map(locais).fillna(0).astype(int),
        "doi": nos["DOI"], "description": descricao_doc(nos),
    })
    pesos = {"Citations": "citacoes_globais", "Local citations": "citacoes_locais"}
    scores = {"Pub. year": "ano", "Citations": "citacoes_globais"}
    return nos, arestas, pesos, scores, "citacoes_locais"


def rede_palavras(df, palavras, cfg):
    ocorr = palavras.groupby("palavra")["doc_id"].nunique()
    manter = ocorr[ocorr >= cfg["MIN_OCORRENCIAS_PALAVRA"]].index
    p = palavras[palavras["palavra"].isin(manter)]
    arestas = pares_por_item(p, "palavra", "doc_id")
    info = p.merge(df[["doc_id", "ano", "citacoes_globais"]], on="doc_id")
    g = info.groupby("palavra").agg(ocorrencias=("doc_id", "nunique"),
                                    ano_medio=("ano", "mean"),
                                    citacoes_medias=("citacoes_globais", "mean")).reset_index()
    nos = g.rename(columns={"palavra": "no"}).assign(label=lambda x: x["no"])
    pesos = {"Occurrences": "ocorrencias"}
    scores = {"Avg. pub. year": "ano_medio", "Avg. citations": "citacoes_medias"}
    return nos, arestas, pesos, scores, "ocorrencias"


def rede_coautoria(df, autores, cfg):
    n_aut = autores.groupby("doc_id").size()
    validos = n_aut[n_aut <= cfg["MAX_AUTORES_POR_DOC"]].index
    a = autores[autores["doc_id"].isin(validos)]
    ndocs = a.groupby("autor_id")["doc_id"].nunique()
    manter = ndocs[ndocs >= cfg["MIN_DOCS_AUTOR"]].index
    a = a[a["autor_id"].isin(manter)]
    arestas = pares_por_item(a, "autor_id", "doc_id")
    info = a.merge(df[["doc_id", "ano", "citacoes_globais"]], on="doc_id")
    g = info.groupby(["autor_id", "autor"]).agg(documentos=("doc_id", "nunique"),
                                                citacoes=("citacoes_globais", "sum"),
                                                ano_medio=("ano", "mean"),
                                                citacoes_medias=("citacoes_globais", "mean")).reset_index()
    g = g.drop_duplicates("autor_id")
    nos = g.rename(columns={"autor_id": "no", "autor": "label"})
    pesos = {"Documents": "documentos", "Citations": "citacoes"}
    scores = {"Avg. pub. year": "ano_medio", "Avg. citations": "citacoes_medias"}
    return nos, arestas, pesos, scores, "documentos"


# =============================================================================
# 4. NETWORKX: GRAFO, LOUVAIN E KAMADA-KAWAI
# =============================================================================
def montar_grafo(nos, arestas):
    G = nx.Graph()
    for row in nos.to_dict("records"):
        G.add_node(row["no"], **{k: v for k, v in row.items() if k != "no"})
    for o, d, w in arestas[["origem", "destino", "peso"]].itertuples(index=False, name=None):
        if o in G and d in G:
            G.add_edge(o, d, peso=float(w), distancia=1.0 / math.sqrt(float(w)))
    return G


def clusters_louvain(G, resolucao, semente):
    comunidades = louvain_communities(G, weight="peso", resolution=resolucao, seed=semente)
    comunidades = sorted(comunidades, key=lambda c: (-len(c), str(min(c, key=str))))
    return {n: i + 1 for i, c in enumerate(comunidades) for n in c}


def layout_kamada_kawai(G):
    """
    Kamada-Kawai em cada componente conectado (a distância ideal entre dois nós é o
    caminho mínimo usando 1/raiz(peso), ou seja, ligações fortes = nós próximos,
    sem espremer o centro da rede). Os
    componentes são então organizados lado a lado, do maior para o menor, e as
    coordenadas finais são normalizadas para o intervalo [-1, 1].
    """
    componentes = sorted(nx.connected_components(G), key=len, reverse=True)
    blocos = []
    for c in componentes:
        H = G.subgraph(c)
        n = len(c)
        if n == 1:
            pos = {next(iter(c)): np.zeros(2)}
        elif n == 2:
            a, b = list(c)
            pos = {a: np.array([-0.5, 0.0]), b: np.array([0.5, 0.0])}
        else:
            pos = nx.kamada_kawai_layout(H, weight="distancia")
        nomes = list(pos)
        xy = np.array([pos[k] for k in nomes], dtype=float)
        xy -= xy.mean(axis=0)
        raio_atual = max(np.linalg.norm(xy, axis=1).max(), 1e-9)
        raio_alvo = 0.5 if n == 1 else math.sqrt(n)
        blocos.append((nomes, xy * (raio_alvo / raio_atual) if n > 1 else xy, raio_alvo))

    # empacotamento em prateleiras
    largura = max(2 * blocos[0][2], math.sqrt(sum((2 * r) ** 2 for *_, r in blocos)) * 1.3)
    folga, x, y, altura_linha = 1.0, 0.0, 0.0, 0.0
    final = {}
    for nomes, xy, r in blocos:
        if x > 0 and x + 2 * r > largura:
            x, y, altura_linha = 0.0, y + altura_linha + folga, 0.0
        centro = np.array([x + r, -(y + r)])
        for k, p in zip(nomes, xy):
            final[k] = p + centro
        x += 2 * r + folga
        altura_linha = max(altura_linha, 2 * r)

    xy = np.array(list(final.values()))
    meio = (xy.max(axis=0) + xy.min(axis=0)) / 2
    escala = max((xy.max(axis=0) - xy.min(axis=0)).max() / 2, 1e-9)
    return {k: (v - meio) / escala for k, v in final.items()}


def processar_rede(nos, arestas, cfg):
    G = montar_grafo(nos, arestas)
    if cfg["APENAS_MAIOR_COMPONENTE"] and G.number_of_nodes():
        G = G.subgraph(max(nx.connected_components(G), key=len)).copy()
    log(f"  Louvain em {G.number_of_nodes()} nós...")
    cluster = clusters_louvain(G, cfg["RESOLUCAO_LOUVAIN"], cfg["SEMENTE"])
    log("  Kamada-Kawai (redes com mais de 1.000 nós podem levar alguns minutos)...")
    pos = layout_kamada_kawai(G)
    nx.set_node_attributes(G, cluster, "cluster")
    nx.set_node_attributes(G, {k: float(v[0]) for k, v in pos.items()}, "x")
    nx.set_node_attributes(G, {k: float(v[1]) for k, v in pos.items()}, "y")
    nx.set_node_attributes(G, dict(G.degree()), "links")
    nx.set_node_attributes(G, dict(G.degree(weight="peso")), "tls")

    tabela = pd.DataFrame([{"no": n, **d} for n, d in G.nodes(data=True)])
    tabela["tls"] = tabela["tls"].astype(float).round().astype(int)
    tabela = tabela.sort_values(["cluster", "tls"], ascending=[True, False]).reset_index(drop=True)
    tabela.insert(0, "id", np.arange(1, len(tabela) + 1))
    return G, tabela


# =============================================================================
# 5. EXPORTAÇÃO (VOSviewer + tabelas + GraphML + figura)
# =============================================================================
PALETA = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
CINZA = "#b8b8b8"


def exportar(G, tabela, pesos, scores, peso_tamanho, pasta, titulo, cfg):
    pasta.mkdir(parents=True, exist_ok=True)
    id_de = dict(zip(tabela["no"], tabela["id"]))

    # --- map file do VOSviewer
    m = pd.DataFrame({"id": tabela["id"], "label": tabela["label"].map(limpar_rotulo),
                      "x": tabela["x"].round(6), "y": tabela["y"].round(6),
                      "cluster": tabela["cluster"]})
    m["weight<Links>"] = tabela["links"]
    m["weight<Total link strength>"] = tabela["tls"]
    for nome, col in pesos.items():
        m[f"weight<{nome}>"] = tabela[col].fillna(0).astype(int)
    for nome, col in scores.items():
        m[f"score<{nome}>"] = pd.to_numeric(tabela[col], errors="coerce").round(2)
    if "description" in tabela:
        m["description"] = tabela["description"].map(limpar_rotulo)
    m.to_csv(pasta / "vosviewer_map.txt", sep="\t", index=False, encoding="utf-8")

    # --- network file do VOSviewer (sem cabeçalho: id1, id2, força)
    rede = pd.DataFrame([(id_de[a], id_de[b], int(round(d["peso"])))
                         for a, b, d in G.edges(data=True)], columns=["id1", "id2", "forca"])
    rede = rede.sort_values(["id1", "id2"])
    rede.to_csv(pasta / "vosviewer_network.txt", sep="\t", index=False, header=False, encoding="utf-8")

    # --- tabelas para Excel
    tabela.drop(columns=["description"], errors="ignore").to_csv(
        pasta / "nos.csv", index=False, encoding="utf-8-sig")
    rotulo = dict(zip(tabela["no"], tabela["label"]))
    clus = dict(zip(tabela["no"], tabela["cluster"]))
    pd.DataFrame([{"origem_id": id_de[a], "origem": rotulo[a], "destino_id": id_de[b],
                   "destino": rotulo[b], "peso": d["peso"],
                   "mesmo_cluster": clus[a] == clus[b]} for a, b, d in G.edges(data=True)]
                 ).sort_values("peso", ascending=False).to_csv(
        pasta / "arestas.csv", index=False, encoding="utf-8-sig")

    resumo = (tabela.sort_values("tls", ascending=False).groupby("cluster")
              .agg(n_nos=("id", "size"),
                   principais=("label", lambda s: "; ".join(s.head(10).map(str)))).reset_index())
    resumo.to_csv(pasta / "clusters.csv", index=False, encoding="utf-8-sig")

    # --- GraphML (Gephi etc.)
    H = nx.relabel_nodes(G, id_de)
    for _, d in H.nodes(data=True):
        for k, v in list(d.items()):
            d[k] = "" if v is None or (isinstance(v, float) and math.isnan(v)) else (
                v if isinstance(v, (int, float, str)) else str(v))
    nx.write_graphml(H, pasta / "rede.graphml")

    if cfg["GERAR_FIGURAS"] and len(tabela):
        desenhar(G, tabela, peso_tamanho, pasta / "rede.png", titulo, cfg)


def desenhar(G, tabela, peso_tamanho, arquivo, titulo, cfg):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.lines import Line2D

    pos = {n: (x, y) for n, x, y in zip(tabela["no"], tabela["x"], tabela["y"])}
    cor = {n: PALETA[c - 1] if c <= len(PALETA) else CINZA
           for n, c in zip(tabela["no"], tabela["cluster"])}
    fig, ax = plt.subplots(figsize=(12, 12), dpi=200)
    fig.patch.set_facecolor("white")

    if G.number_of_edges():
        segs = [(pos[a], pos[b]) for a, b in G.edges()]
        w = np.array([d["peso"] for *_, d in G.edges(data=True)])
        lw = 0.2 + 1.3 * (w - w.min()) / (np.ptp(w) or 1)
        ax.add_collection(LineCollection(segs, linewidths=lw, colors="#9c9c9c", alpha=0.25, zorder=1))

    tam = pd.to_numeric(tabela[peso_tamanho], errors="coerce").fillna(0).clip(lower=0)
    s = 12 + 400 * np.sqrt(tam / (tam.max() or 1))
    ax.scatter(tabela["x"], tabela["y"], s=s, c=[cor[n] for n in tabela["no"]],
               edgecolors="white", linewidths=0.6, zorder=2)

    # rótulos dos maiores nós, pulando os que colidiriam com um rótulo já colocado
    import matplotlib.patheffects as pe
    xmin, xmax = tabela["x"].min(), tabela["x"].max()
    ymin, ymax = tabela["y"].min(), tabela["y"].max()
    dx, dy = (xmax - xmin) or 1, (ymax - ymin) or 1
    colocados = []
    for r in tabela.assign(_t=tam).sort_values("_t", ascending=False).itertuples():
        if len(colocados) >= cfg["ROTULOS_NA_FIGURA"]:
            break
        txt = str(r.label)[:40]
        w, h = 0.0085 * len(txt) * dx, 0.022 * dy      # caixa aproximada do texto
        caixa = (r.x, r.y, r.x + w, r.y + h)
        if any(not (caixa[2] < c[0] or caixa[0] > c[2] or caixa[3] < c[1] or caixa[1] > c[3])
               for c in colocados):
            continue
        colocados.append(caixa)
        ax.annotate(txt, (r.x, r.y), xytext=(3, 3), textcoords="offset points", fontsize=7,
                    color="#1f1f1f", zorder=3,
                    path_effects=[pe.withStroke(linewidth=2.5, foreground="white")])

    n_cl = tabela["cluster"].max()
    tamanhos = tabela["cluster"].value_counts()
    itens = [Line2D([0], [0], marker="o", color="w", markerfacecolor=PALETA[i - 1], markersize=8,
                    label=f"Cluster {i} ({tamanhos.get(i, 0)})") for i in range(1, min(n_cl, 8) + 1)]
    if n_cl > 8:
        resto = int(tamanhos[tamanhos.index > 8].sum())
        itens.append(Line2D([0], [0], marker="o", color="w", markerfacecolor=CINZA, markersize=8,
                            label=f"Clusters 9-{n_cl} ({resto})"))
    ax.legend(handles=itens, loc="upper left", bbox_to_anchor=(0, -0.01), ncol=5,
              frameon=False, fontsize=8)
    ax.set_title(f"{titulo}\n{len(tabela)} nós · {G.number_of_edges()} ligações · {n_cl} clusters "
                 "(Louvain) · layout Kamada-Kawai", fontsize=11, loc="left", color="#1f1f1f")
    ax.set_aspect("equal")
    ax.axis("off")
    ax.margins(0.03)
    fig.savefig(arquivo, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# =============================================================================
# 6. EXECUÇÃO
# =============================================================================
def main():
    ap = argparse.ArgumentParser(description="Redes bibliométricas (pandas + NetworkX) para o VOSviewer")
    ap.add_argument("entrada", help="CSV exportado do Scopus/WoS")
    ap.add_argument("--saida", default="resultados_bibliometria")
    ap.add_argument("--min-refs", type=int, default=CONFIG["MIN_REFS_ACOPLAMENTO"])
    ap.add_argument("--min-citacoes", type=int, default=CONFIG["MIN_CITACOES_GLOBAIS"])
    ap.add_argument("--campo-palavras", default=CONFIG["CAMPO_PALAVRAS"])
    ap.add_argument("--min-ocorrencias", type=int, default=CONFIG["MIN_OCORRENCIAS_PALAVRA"])
    ap.add_argument("--tesauro", default=CONFIG["TESAURO"])
    ap.add_argument("--sem-unificar-variantes", action="store_true")
    ap.add_argument("--min-docs-autor", type=int, default=CONFIG["MIN_DOCS_AUTOR"])
    ap.add_argument("--max-autores-doc", type=int, default=CONFIG["MAX_AUTORES_POR_DOC"])
    ap.add_argument("--resolucao", type=float, default=CONFIG["RESOLUCAO_LOUVAIN"])
    ap.add_argument("--maior-componente", action="store_true", default=CONFIG["APENAS_MAIOR_COMPONENTE"])
    ap.add_argument("--sem-figuras", action="store_true")
    a = ap.parse_args()

    cfg = dict(CONFIG)
    cfg.update(MIN_REFS_ACOPLAMENTO=a.min_refs, MIN_CITACOES_GLOBAIS=a.min_citacoes,
               CAMPO_PALAVRAS=a.campo_palavras, MIN_OCORRENCIAS_PALAVRA=a.min_ocorrencias,
               TESAURO=a.tesauro, UNIFICAR_VARIANTES=not a.sem_unificar_variantes, MIN_DOCS_AUTOR=a.min_docs_autor,
               MAX_AUTORES_POR_DOC=a.max_autores_doc, RESOLUCAO_LOUVAIN=a.resolucao,
               APENAS_MAIOR_COMPONENTE=a.maior_componente, GERAR_FIGURAS=not a.sem_figuras)
    saida = Path(a.saida)
    saida.mkdir(parents=True, exist_ok=True)

    log("Lendo a base...")
    df = carregar_base(a.entrada)
    log(f"{len(df)} documentos")

    log("Estruturando referências, autores e palavras-chave...")
    refs = estruturar_referencias(df)
    autores = estruturar_autores(df)
    palavras = estruturar_palavras(df, cfg["CAMPO_PALAVRAS"], cfg["TESAURO"],
                                   unificar=cfg["UNIFICAR_VARIANTES"],
                                   arquivo_mapa=saida / "tesauro_variantes_aplicado.txt")
    refs.to_csv(saida / "referencias_estruturadas.csv", index=False, encoding="utf-8-sig")
    autores.to_csv(saida / "autores_por_documento.csv", index=False, encoding="utf-8-sig")
    (palavras.groupby("palavra").size().sort_values(ascending=False).rename("ocorrencias")
     .to_csv(saida / "palavras_frequencia.csv", encoding="utf-8-sig"))
    log(f"{refs['doc_id'].nunique()} documentos com referências · {len(refs)} citações · "
        f"{refs['ref_chave'].nunique()} obras citadas distintas")

    redes = [
        ("01_acoplamento_bibliografico",
         f"Acoplamento bibliográfico de documentos (≥ {cfg['MIN_REFS_ACOPLAMENTO']} referências em comum)",
         lambda: rede_acoplamento(df, refs, cfg)),
        ("02_citacao_documentos", "Citação entre documentos da base", lambda: rede_citacao(df, refs, cfg)),
        ("03_coocorrencia_palavras",
         f"Co-ocorrência de palavras-chave ({cfg['CAMPO_PALAVRAS']}, ≥ {cfg['MIN_OCORRENCIAS_PALAVRA']} ocorrências)",
         lambda: rede_palavras(df, palavras, cfg)),
        ("04_coautoria_autores",
         f"Coautoria de autores (≥ {cfg['MIN_DOCS_AUTOR']} documentos)", lambda: rede_coautoria(df, autores, cfg)),
    ]

    resumo = []
    for pasta, titulo, construir in redes:
        log(f"Rede: {titulo}")
        nos, arestas, pesos, scores, peso_tamanho = construir()
        G, tabela = processar_rede(nos, arestas, cfg)
        exportar(G, tabela, pesos, scores, peso_tamanho, saida / pasta, titulo, cfg)
        n_comp = nx.number_connected_components(G) if G.number_of_nodes() else 0
        maior = len(max(nx.connected_components(G), key=len)) if G.number_of_nodes() else 0
        resumo.append({"rede": pasta, "nos": G.number_of_nodes(), "ligacoes": G.number_of_edges(),
                       "forca_total": int(sum(d["peso"] for *_, d in G.edges(data=True))),
                       "clusters_louvain": int(tabela["cluster"].max()) if len(tabela) else 0,
                       "componentes": n_comp, "maior_componente": maior,
                       "densidade": round(nx.density(G), 5) if G.number_of_nodes() > 1 else 0})
        log(f"  {resumo[-1]['nos']} nós · {resumo[-1]['ligacoes']} ligações · "
            f"{resumo[-1]['clusters_louvain']} clusters")

    # documento x cluster nas redes de documentos
    docs = df[["doc_id", "rotulo", "Authors", "Title", "Year", "Source title", "DOI", "citacoes_globais"]].copy()
    docs["n_referencias"] = docs["doc_id"].map(refs.groupby("doc_id").size()).fillna(0).astype(int)
    for pasta, col in [("01_acoplamento_bibliografico", "cluster_acoplamento"),
                       ("02_citacao_documentos", "cluster_citacao")]:
        t = pd.read_csv(saida / pasta / "nos.csv", encoding="utf-8-sig")
        docs[col] = docs["doc_id"].map(dict(zip(t["no"], t["cluster"]))).astype("Int64")
    docs.to_csv(saida / "documentos_processados.csv", index=False, encoding="utf-8-sig")

    pd.DataFrame(resumo).to_csv(saida / "resumo_redes.csv", index=False, encoding="utf-8-sig")
    log(f"Pronto. Resultados em: {saida.resolve()}")
    print(pd.DataFrame(resumo).to_string(index=False))


if __name__ == "__main__":
    main()
