# Sistema de Apoio à Decisão para Planejamento de Backhaul

**Análise de enlaces de fibra óptica e micro-ondas e planejamento de rotas em redes móveis utilizando algoritmos de grafos.**

## Sobre o projeto

Este projeto consiste no desenvolvimento de um Sistema de Apoio à Decisão (SAD) voltado ao planejamento preliminar de backhaul em redes móveis, considerando aspectos geográficos, técnicos e econômicos para apoiar a escolha de tecnologias de transmissão.

A aplicação foi desenvolvida em Python e possui interface gráfica, permitindo realizar análises individuais de enlaces entre estações e planejamento de rotas entre Estações Rádio Base (ERBs).

O sistema foi desenvolvido como parte do Trabalho de Conclusão de Curso (TCC) em Engenharia da Computação, na Universidade Veiga de Almeida (UVA).

## Funcionalidades

### 1. Análise de enlaces: Fibra óptica × Micro-ondas

Permite informar as coordenadas geográficas de dois sites e realizar uma análise preliminar das alternativas de transmissão.

**Fibra óptica:**
- Estimativa do comprimento do percurso a partir de um fator de rota configurável.
- Estimativa de custos com base em parâmetros econômicos do cenário.
- Estimativa de latência de propagação.
- Consideração de capacidade e disponibilidade configuradas.

**Micro-ondas:**
- Consulta do perfil de elevação do terreno.
- Análise de linha de visada (LOS).
- Verificação da primeira zona de Fresnel, considerando 60% de desobstrução.
- Estimativa da atenuação específica por chuva conforme a ITU-R P.838-3.
- Avaliação simplificada da margem de desvanecimento.
- Estimativa de latência, capacidade e disponibilidade configuradas.

### 2. Análise multicritério

O sistema compara as alternativas tecnológicas por meio de uma abordagem multicritério, considerando:

- Custo estimado;
- Latência;
- Disponibilidade;
- Capacidade de transmissão.

Os critérios são normalizados e combinados por meio de pesos configuráveis, permitindo gerar uma recomendação de acordo com as condições estabelecidas no cenário de simulação.

### 3. Planejamento por grafos e algoritmo de Dijkstra

A aplicação também permite importar uma planilha de ERBs e selecionar estações de origem e destino, considerando filtros de:

- Unidade federativa;
- Município;
- Operadora;
- Número de vizinhos por estação;
- Alcance máximo entre estações.

A partir dos parâmetros definidos, o sistema constrói um grafo não direcionado de conexões candidatas entre ERBs e utiliza o algoritmo de Dijkstra para encontrar o caminho de menor distância geográfica acumulada.

O resultado apresenta as estações que compõem a rota, as distâncias entre os trechos e uma representação gráfica do percurso calculado.

**Importante:** as conexões geradas representam possibilidades geográficas de interligação, não enlaces físicos ou infraestruturas de transmissão comprovadamente existentes.

### Base de dados

O repositório disponibiliza uma planilha Excel (`base_erbs.xlsx`) com dados de Estações Rádio Base (ERBs), utilizada como entrada para a funcionalidade de planejamento de backhaul por meio de grafos e do algoritmo de Dijkstra.

A planilha contém informações como identificação da estação, operadora, município, UF e coordenadas geográficas, permitindo a aplicação dos filtros e a geração de rotas entre as ERBs.

Para utilizar essa funcionalidade, basta importar a planilha disponibilizada no repositório diretamente pela interface do sistema.


## Tecnologias e bibliotecas

| Tecnologia | Aplicação |
|---|---|
| Python | Desenvolvimento da aplicação |
| Tkinter / ttk | Interface gráfica |
| NumPy | Operações numéricas |
| Matplotlib | Visualização gráfica dos resultados |
| OpenPyXL | Leitura de planilhas Excel |
| PyProj | Cálculos geodésicos e distâncias entre coordenadas |
| Requests | Consulta de dados geográficos por API |
| Heapq | Implementação da fila de prioridade do Dijkstra |
| ReportLab | Exportação de relatórios em PDF |

## Fontes de dados e referências metodológicas

- **ITU-R P.838-3:** modelo de atenuação específica por chuva em enlaces de rádio.
- **ITU-R P.530:** recomendações para propagação e análise de disponibilidade de enlaces terrestres em linha de visada.
- **Open-Meteo Elevation API:** consulta de dados de elevação do terreno.
- **Copernicus DEM GLO-90:** modelo digital de elevação utilizado como referência da base de dados de altitude disponibilizada pela API.

## Requisitos

- Python 3.10 ou superior;
- Conexão com a internet para consulta de dados de elevação;
- Planilha Excel de ERBs para utilizar o módulo de planejamento por grafos.

## Instalação

Clone o repositório:

```bash
git clone https://github.com/SEU-USUARIO/sistema-planejamento-backhaul.git
```

Entre na pasta do projeto:

```bash
cd sistema-planejamento-backhaul
```

Instale as dependências:

```bash
pip install -r requirements.txt
```

Execute a aplicação:

```bash
python main.py
```

Para exportar relatórios em PDF, também é necessário instalar o ReportLab, caso não esteja incluído nas dependências:

```bash
pip install reportlab
```

## Parâmetros e limitações

O sistema é um protótipo acadêmico de análise preliminar. Seus resultados dependem dos parâmetros e das hipóteses definidos no código.

Entre as principais limitações estão:

- O perfil de elevação não identifica necessariamente edificações, vegetação e todos os obstáculos existentes no percurso.
- A análise de chuva é simplificada e não substitui o procedimento estatístico de disponibilidade recomendado pela ITU-R P.530.
- Os custos são estimativas de cenário, não cotações comerciais.
- Os valores de capacidade e disponibilidade são perfis configurados, não garantias universais das tecnologias.
- A estimativa do percurso de fibra não representa uma rota física efetivamente levantada.
- O planejamento por grafos considera distâncias geográficas entre ERBs e não comprova a existência de infraestrutura de transmissão entre elas.

Portanto, os resultados devem ser interpretados como subsídios para planejamento preliminar, não como substitutos de levantamentos de campo ou projetos executivos.

## Objetivo acadêmico

O projeto busca demonstrar como técnicas de programação, análise multicritério, modelagem geográfica e algoritmos de grafos podem ser combinados no desenvolvimento de uma ferramenta computacional de apoio ao planejamento de redes de telecomunicações.

---

**Desenvolvido por Fabielly Rezende**  
Engenharia da Computação — Universidade Veiga de Almeida (UVA)
