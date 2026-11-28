# Análise bibliométrica em Python para o VOSviewer

Script em Python que processa uma base bibliográfica exportada do **Scopus**, **Web of Science** e **JSTOR** e constrói quatro redes bibliométricas, prontas para abrir no **VOSviewer**:

1. **Acoplamento bibliográfico** de documentos (corte padrão: mínimo de 5 referências em comum)
2. **Citação** entre documentos da base
3. **Co-ocorrência** de palavras-chave
4. **Coautoria** entre autores

O tratamento dos dados é feito com **pandas**, e as redes são construídas com **NetworkX**. O posicionamento dos nós usa o método **Kamada-Kawai**, e os clusters são definidos pelo algoritmo **Louvain**.

---

## Sumário

- [Requisitos](#requisitos)
- [Instalação](#instalação)
- [Base de entrada](#base-de-entrada)
- [Como usar](#como-usar)
- [Opções](#opções)
- [Arquivos gerados](#arquivos-gerados)
- [Como abrir no VOSviewer](#como-abrir-no-vosviewer)
- [Metodologia](#metodologia)
- [Limitações conhecidas](#limitações-conhecidas)
- [Referências](#referências)
- [Licença](#licença)

---

## Requisitos

- Python 3.9 ou superior
- pandas
- networkx ≥ 3.0 (o Louvain já vem incluído em `networkx.algorithms.community`)
- scipy (usado pelo NetworkX no Kamada-Kawai)
- matplotlib (para as figuras de prévia)

## Instalação

```bash
git clone https://github.com/<seu-usuario>/<seu-repositorio>.git
cd <seu-repositorio>
pip install pandas networkx scipy matplotlib
```

## Base de entrada

Um arquivo **CSV no formato de exportação do Scopus**. Bases unificadas Scopus + Web of Science também funcionam, desde que tenham as colunas abaixo.

| Coluna | Uso |
|---|---|
| `Authors` | primeiro autor, rótulos e coautoria |
| `Author full names` | nome completo dos autores |
| `Author(s) ID` | identificação única dos autores (Scopus Author ID) |
| `Title` | rótulos e correspondência de citações |
| `Year` | rótulos, ano médio e correspondência de citações |
| `Source title` | descrição dos documentos |
| `Page start` | correspondência de citações (registros do WoS) |
| `Cited by` | citações globais |
| `DOI` | correspondência de citações |
| `References` | acoplamento bibliográfico e citação |
| `Author Keywords` | co-ocorrência de palavras-chave (ou `Index Keywords`) |
| `Source` | indica a base de origem do registro (`Scopus`, `Web of Science`...) |

As referências podem estar no formato do Scopus ou do Web of Science: o script reconhece os dois.

> **Atenção:** dados exportados do Scopus e do Web of Science costumam ter restrições de licença. Antes de publicar a base no repositório, confira os termos de uso. Uma boa prática é adicionar o CSV ao `.gitignore`.

## Como usar

```bash
python analise_bibliometrica.py base_focal_artigos.csv --saida resultados
```

Exemplos com outros cortes:

```bash
# acoplamento com 10 referências em comum e palavras com 10 ocorrências
python analise_bibliometrica.py base.csv --min-refs 10 --min-ocorrencias 10

# só o maior conjunto conectado de cada rede (como o padrão do VOSviewer)
python analise_bibliometrica.py base.csv --maior-componente

# usando um tesauro próprio para as palavras-chave
python analise_bibliometrica.py base.csv --tesauro tesauro_palavras.txt
```

O tempo de execução depende do tamanho da base. Com cerca de 2.300 documentos, leva em torno de 3 minutos. A maior parte desse tempo vai para o Kamada-Kawai em redes com mais de 1.000 nós.

## Opções

| Opção | Padrão | Descrição |
|---|---|---|
| `--saida` | `resultados_bibliometria` | pasta onde os resultados são salvos |
| `--min-refs` | `5` | mínimo de referências em comum para dois documentos se ligarem (acoplamento) |
| `--min-citacoes` | `0` | mínimo de citações globais (`Cited by`) para o documento entrar na rede de citação |
| `--campo-palavras` | `Author Keywords` | campo usado na co-ocorrência (`Author Keywords` ou `Index Keywords`) |
| `--min-ocorrencias` | `5` | mínimo de documentos em que a palavra-chave aparece |
| `--tesauro` | — | arquivo de tesauro no formato do VOSviewer (`label` ⇥ `replace by`) |
| `--sem-unificar-variantes` | — | desliga a junção automática de variantes (hífen/espaço, singular/plural) |
| `--min-docs-autor` | `2` | mínimo de documentos por autor (coautoria) |
| `--max-autores-doc` | `25` | ignora documentos com mais autores que isso na coautoria |
| `--resolucao` | `1.0` | resolução do Louvain (valores maiores geram mais clusters, e menores geram menos clusters) |
| `--maior-componente` | — | mantém só o maior conjunto conectado de cada rede |
| `--sem-figuras` | — | não gera as figuras PNG |

Os mesmos valores podem ser alterados direto no dicionário `CONFIG`, no início do script.

## Arquivos gerados

```
resultados/
├── 01_acoplamento_bibliografico/
│   ├── vosviewer_map.txt        # map file do VOSviewer
│   ├── vosviewer_network.txt    # network file do VOSviewer
│   ├── nos.csv                  # nós com cluster, coordenadas e métricas
│   ├── arestas.csv              # ligações com força e rótulos
│   ├── clusters.csv             # tamanho e principais itens de cada cluster
│   ├── rede.graphml             # grafo completo (Gephi, Cytoscape...)
│   └── rede.png                 # prévia da rede
├── 02_citacao_documentos/       # mesma estrutura
├── 03_coocorrencia_palavras/    # mesma estrutura
├── 04_coautoria_autores/        # mesma estrutura
├── documentos_processados.csv   # documentos com nº de referências e cluster em cada rede
├── referencias_estruturadas.csv # uma linha por documento × referência, com a chave da obra citada
├── autores_por_documento.csv    # uma linha por documento × autor
├── palavras_frequencia.csv      # frequência de cada palavra-chave (base para montar um tesauro)
├── tesauro_variantes_aplicado.txt  # variantes unificadas automaticamente
└── resumo_redes.csv             # nós, ligações, clusters, componentes e densidade de cada rede
```

Os CSVs são salvos em UTF-8 com BOM, para abrir corretamente no Excel. Já os arquivos do VOSviewer usam UTF-8 sem BOM, separados por tabulação.

### Conteúdo do map file

| Coluna | Conteúdo |
|---|---|
| `id`, `label` | identificador e rótulo do nó |
| `x`, `y` | coordenadas do Kamada-Kawai, normalizadas em [-1, 1] |
| `cluster` | cluster do Louvain (1 = maior cluster) |
| `weight<Links>` | número de ligações |
| `weight<Total link strength>` | soma da força das ligações |
| `weight<...>` | peso específico de cada rede: `Citations`, `Local citations`, `Occurrences` ou `Documents` |
| `score<...>` | ano de publicação (ou ano médio) e citações (ou média de citações), para a visualização de sobreposição |
| `description` | título, autores, revista e DOI (só nas redes de documentos) |

## Como abrir no VOSviewer

Existem duas formas, dependendo de qual layout e quais clusters você quer usar:

- **Manter o Kamada-Kawai e os clusters Louvain calculados no Python**
  *File → Open* → selecione o `vosviewer_map.txt` como *map file* e o `vosviewer_network.txt` como *network file*.

- **Deixar o VOSviewer recalcular com os métodos dele**
  *Create → Create a map based on network data* → *Read data from VOSviewer files* → selecione os mesmos dois arquivos.

Depois de abrir:
- *Network visualization*: cores por cluster.
- *Overlay visualization*: escolha o score de ano para ver a evolução temporal da rede.
- *Density visualization*: mostra as áreas de maior concentração.
- Em *Weights*, escolha o que define o tamanho dos nós (citações, ocorrências, documentos etc.).

## Metodologia

### 1. Estruturação das referências

No Scopus, as referências **e** os autores dentro de cada referência são separados por `; `. O script remonta cada referência identificando os segmentos que são só nomes de autor (por exemplo, `Wang J.`). Ele também corrige títulos que contêm `;`.

Cada obra citada recebe uma chave única:

```
sobrenome do primeiro autor | ano | início do título (50 caracteres, sem acentos e pontuação)
```

As referências no formato do Web of Science não trazem título. Por isso, são associadas à chave do Scopus pelo trio **sobrenome + ano + página inicial**. Quando não há correspondência, recebem uma chave própria.

### 2. Acoplamento bibliográfico

Dois documentos estão acoplados quando citam as mesmas obras (Kessler, 1963). A força da ligação é o **número de referências em comum**. Só entram as ligações com força ≥ `--min-refs`. A contagem é feita com uma auto-junção da tabela documento × referência no pandas.

### 3. Citação entre documentos

Uma ligação A → B é criada quando uma referência de A corresponde ao documento B da base. Os critérios são testados nesta ordem:
1. DOI igual;
2. mesmo sobrenome do primeiro autor + mesmo início de título, com tolerância de ±1 ano (para cobrir diferenças entre publicação *online* e impressa);
3. sobrenome + ano + página inicial (para referências do WoS).

O layout e o Louvain usam a rede sem direção, como faz o VOSviewer. A direção fica registrada em `arestas.csv` e nas citações locais.

### 4. Co-ocorrência de palavras-chave

As palavras-chave são normalizadas: minúsculas, sem acentos, sem marcação HTML (por exemplo, `CO<sub>2</sub>`) e com espaços padronizados. Variantes triviais (`eu-ets` / `eu ets`, singular/plural em "s") são unificadas na forma mais frequente. A força da ligação é o número de documentos em que as duas palavras aparecem juntas (contagem completa).

### 5. Coautoria

Os autores são identificados pelo **Scopus Author ID**, o que evita juntar homônimos (por exemplo, diferentes "Wang J."). Nos registros sem ID (WoS/JSTOR), o nome é associado ao ID do Scopus quando a correspondência é única. A força da ligação é o número de documentos escritos em conjunto.

### 6. Clusters: Louvain

A detecção de comunidades usa `networkx.algorithms.community.louvain_communities`, com a força das ligações como peso, `resolution` configurável e semente fixa (`seed=42`), o que torna os resultados reproduzíveis. Os clusters são numerados do maior para o menor.

### 7. Layout: Kamada-Kawai

Os nós são posicionados com `networkx.kamada_kawai_layout`. A distância ideal entre dois nós é o caminho mínimo na rede, usando **1/√(força da ligação)** como comprimento de cada ligação. Assim, ligações mais fortes aproximam os nós sem comprimir demais o centro da rede.

Como o Kamada-Kawai não lida bem com redes desconectadas, cada parte conectada é posicionada separadamente. Depois, as partes são organizadas lado a lado, da maior para a menor, e as coordenadas finais são normalizadas no intervalo [-1, 1].

## Limitações conhecidas

- **Variações na forma de citar.** Uma mesma obra citada com grafias muito diferentes (sobrenome escrito de outro jeito, título traduzido, ano errado) pode gerar chaves distintas. Isso reduz um pouco o acoplamento.
- **Referências do Web of Science.** Só se ligam às do Scopus quando o trio sobrenome + ano + página coincide. Livros, relatórios e artigos sem página tendem a ficar separados.
- **Autores sem ID do Scopus.** São identificados pelo nome, o que pode juntar ou separar homônimos por engano.
- **Sinônimos de palavras-chave.** Termos como `eu ets` e `european union emissions trading system` não são unificados automaticamente. Use um tesauro (`--tesauro`), montado a partir de `palavras_frequencia.csv`.
- **Tempo de execução.** O Kamada-Kawai tem custo quadrático no número de nós. Redes com vários milhares de nós podem levar muitos minutos.

## Referências

- Blondel, V. D., Guillaume, J.-L., Lambiotte, R., & Lefebvre, E. (2008). Fast unfolding of communities in large networks. *Journal of Statistical Mechanics: Theory and Experiment*, 2008(10), P10008.
- Hagberg, A. A., Schult, D. A., & Swart, P. J. (2008). Exploring network structure, dynamics, and function using NetworkX. *Proceedings of the 7th Python in Science Conference (SciPy 2008)*, 11–15.
- Kamada, T., & Kawai, S. (1989). An algorithm for drawing general undirected graphs. *Information Processing Letters*, 31(1), 7–15.
- Kessler, M. M. (1963). Bibliographic coupling between scientific papers. *American Documentation*, 14(1), 10–25.
- McKinney, W. (2010). Data structures for statistical computing in Python. *Proceedings of the 9th Python in Science Conference*, 56–61.
- Van Eck, N. J., & Waltman, L. (2010). Software survey: VOSviewer, a computer program for bibliometric mapping. *Scientometrics*, 84(2), 523–538.

## Licença

Defina a licença do projeto (por exemplo, [MIT](https://choosealicense.com/licenses/mit/)) e adicione o arquivo `LICENSE` ao repositório.
