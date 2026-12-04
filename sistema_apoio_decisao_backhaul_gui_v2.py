"""Sistema de Apoio à Decisão para Planejamento de Backhaul.

Protótipo gráfico de análise preliminar de enlace.
Referências metodológicas: ITU-R P.838-3 (chuva), ITU-R P.530 (propagação),
Open-Meteo/Copernicus DEM GLO-90 (elevação) e literatura de modelagem de CAPEX
para backhaul. Os índices econômicos e perfis de capacidade/disponibilidade são
parâmetros de cenário, não preços ou garantias universais.
"""

import math
import io
import os
import heapq
from html import escape
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import requests
import numpy as np
from openpyxl import load_workbook
from pyproj import Geod
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

# ---------------------------------------------------------------------
# PARÂMETROS DO CENÁRIO DE SIMULAÇÃO
# ---------------------------------------------------------------------
FREQUENCIA_GHZ = 18.0
POLARIZACAO = "H"  # H = horizontal; V = vertical
TAXA_CHUVA_MM_H = 50.0
MARGEM_DESVANECIMENTO_DB = 25.0
FATOR_RAIO_TERRA = 4 / 3
PERCENTUAL_FRESNEL = 0.60

# O fator de rota é um cenário inicial (20% de acréscimo), não um dado universal.
FATOR_ROTA_FIBRA = 1.20

# Custos estimados em milhares de reais (R$ mil), conforme cenário informado.
# São valores demonstrativos, não cotações comerciais; devem ser calibrados localmente.
CUSTO_FIXO_FIBRA = 15.0
CUSTO_FIBRA_POR_KM = 12.0
CUSTO_FIXO_MICROONDAS = 20.0
CUSTO_MICROONDAS_POR_KM = 1.5

# Requisitos/perfis de simulação, não valores universais das tecnologias.
DEMANDA_CAPACIDADE_MBPS = 500.0
CAPACIDADE_FIBRA_MBPS = 10000.0       # perfil de referência: 10 Gbit/s
CAPACIDADE_MICROONDAS_MBPS = 1000.0   # perfil de referência: 1 Gbit/s

# A latência de propagação é calculada pela distância; estes atrasos de equipamento
# são hipóteses explícitas do cenário e podem ser substituídos por fichas técnicas.
ATRASO_EQUIPAMENTO_FIBRA_MS = 0.5
ATRASO_EQUIPAMENTO_MICROONDAS_MS = 0.5

# Metas de cenário, NÃO disponibilidade calculada pelo modelo de propagação.
DISPONIBILIDADE_FIBRA_PERCENTUAL = 99.95
DISPONIBILIDADE_MICROONDAS_PERCENTUAL = 99.90

# Pesos iguais como ponto de partida neutro; devem ser avaliados em sensibilidade.
PESOS = {"custo": 0.40, "latencia": 0.15, "disponibilidade": 0.20, "capacidade": 0.25}
DISPONIBILIDADE_ALVO_PERCENTUAL = 99.90
NUM_PONTOS_PERFIL = 100

# Coeficientes da recomendação ITU-R P.838-3: (a_j, b_j, c_j).
K_H = [(-5.33980, -0.10008, 1.13098), (-0.35351, 1.26970, 0.45400),
       (-0.23789, 0.86036, 0.15354), (-0.94158, 0.64552, 0.16817)]
K_V = [(-3.80595, 0.56934, 0.81061), (-3.44965, -0.22911, 0.51059),
       (-0.39902, 0.73042, 0.11899), (0.50167, 1.07319, 0.27195)]
ALPHA_H = [(-0.14318, 1.82442, -0.55187), (0.29591, 0.77564, 0.19822),
           (0.32177, 0.63773, 0.13164), (-5.37610, -0.96230, 1.47828),
           (16.1721, -3.29980, 3.43990)]
ALPHA_V = [(-0.07771, 2.33840, -0.76284), (0.56727, 0.95545, 0.54039),
           (-0.20238, 1.14520, 0.26809), (-48.2991, 0.791669, 0.116226),
           (48.5833, 0.791459, 0.116479)]
MK_H, CK_H = -0.18961, 0.71147
MK_V, CK_V = -0.16398, 0.63297
MA_H, CA_H = 0.67849, -1.95537
MA_V, CA_V = -0.053739, 0.83433


def validar_site(site):
    if not -90 <= site["latitude"] <= 90:
        raise ValueError(f"A latitude do {site['nome']} deve estar entre -90 e 90.")
    if not -180 <= site["longitude"] <= 180:
        raise ValueError(f"A longitude do {site['nome']} deve estar entre -180 e 180.")
    if site["altura_antena_m"] < 0:
        raise ValueError(f"A altura da antena do {site['nome']} não pode ser negativa.")


def obter_perfil_online(site_a, site_b, num_pontos=NUM_PONTOS_PERFIL):
    """Consulta elevações do percurso na API pública Open-Meteo."""
    geodesia = Geod(ellps="WGS84")
    lon_a, lat_a = site_a["longitude"], site_a["latitude"]
    lon_b, lat_b = site_b["longitude"], site_b["latitude"]
    _, _, distancia_m = geodesia.inv(lon_a, lat_a, lon_b, lat_b)
    if distancia_m <= 0:
        raise ValueError("Os sites precisam ter coordenadas diferentes.")

    intermediarios = geodesia.npts(lon_a, lat_a, lon_b, lat_b, num_pontos - 2)
    pontos = [(lon_a, lat_a), *intermediarios, (lon_b, lat_b)]
    parametros = {
        "latitude": ",".join(f"{p[1]:.7f}" for p in pontos),
        "longitude": ",".join(f"{p[0]:.7f}" for p in pontos),
    }
    try:
        resposta = requests.get("https://api.open-meteo.com/v1/elevation", params=parametros, timeout=30)
        resposta.raise_for_status()
        dados = resposta.json()
    except requests.RequestException as erro:
        raise RuntimeError("Não foi possível consultar as elevações. Verifique a conexão com a internet e tente novamente.") from erro

    if "elevation" not in dados:
        raise RuntimeError(f"A API não retornou os dados de elevação esperados: {dados}")
    altitudes = np.asarray(dados["elevation"], dtype=float)
    if len(altitudes) != num_pontos or not np.all(np.isfinite(altitudes)):
        raise RuntimeError("A API retornou um perfil de elevação incompleto ou inválido.")
    return distancia_m, np.linspace(0, distancia_m, num_pontos), altitudes


def coeficiente_itu(frequencia_ghz, triplas, m, c, exponenciar=True):
    """Calcula k ou alfa pela ITU-R P.838-3. Só k usa 10**(resultado)."""
    x = math.log10(frequencia_ghz)
    soma = sum(a * math.exp(-((x - b) / cc) ** 2) for a, b, cc in triplas)
    resultado = soma + m * x + c
    return 10 ** resultado if exponenciar else resultado


def atenuacao_especifica_chuva(frequencia_ghz, chuva_mm_h, polarizacao):
    if chuva_mm_h == 0:
        return 0.0, 0.0, 0.0
    if frequencia_ghz <= 0 or chuva_mm_h < 0:
        raise ValueError("Frequência deve ser positiva e taxa de chuva não pode ser negativa.")
    if polarizacao.upper() == "H":
        k = coeficiente_itu(frequencia_ghz, K_H, MK_H, CK_H)
        alfa = coeficiente_itu(frequencia_ghz, ALPHA_H, MA_H, CA_H, exponenciar=False)
    elif polarizacao.upper() == "V":
        k = coeficiente_itu(frequencia_ghz, K_V, MK_V, CK_V)
        alfa = coeficiente_itu(frequencia_ghz, ALPHA_V, MA_V, CA_V, exponenciar=False)
    else:
        raise ValueError("Polarização deve ser H ou V.")
    gamma = k * chuva_mm_h ** alfa
    if not (math.isfinite(k) and math.isfinite(alfa) and math.isfinite(gamma)):
        raise ValueError("O modelo de chuva retornou valores não finitos.")
    return k, alfa, gamma


def analisar_microondas(distancia_m, distancias_m, altitudes_m, site_a, site_b):
    altura_a = altitudes_m[0] + site_a["altura_antena_m"]
    altura_b = altitudes_m[-1] + site_b["altura_antena_m"]
    proporcao = distancias_m / distancia_m
    linha_visada = altura_a + proporcao * (altura_b - altura_a)

    raio_terra_efetivo = FATOR_RAIO_TERRA * 6_371_000.0
    correcao_curvatura = distancias_m * (distancia_m - distancias_m) / (2 * raio_terra_efetivo)
    terreno_efetivo = altitudes_m + correcao_curvatura
    folga = linha_visada - terreno_efetivo

    comprimento_onda = 299_792_458.0 / (FREQUENCIA_GHZ * 1e9)
    d1, d2 = distancias_m, distancia_m - distancias_m
    raio_fresnel = np.sqrt(np.maximum(0, comprimento_onda * d1 * d2 / distancia_m))
    folga_fresnel = folga - PERCENTUAL_FRESNEL * raio_fresnel
    interior = slice(1, -1)
    visada_livre = bool(np.all(folga[interior] > 0))
    fresnel_livre = bool(np.all(folga_fresnel[interior] >= 0))

    k, alfa, gamma = atenuacao_especifica_chuva(FREQUENCIA_GHZ, TAXA_CHUVA_MM_H, POLARIZACAO)
    # Simplificação para o cenário: gamma é aplicado ao comprimento total do enlace.
    # Isso não substitui o cálculo estatístico de disponibilidade da ITU-R P.530.
    # Limite superior simplificado: pressupõe a mesma taxa de chuva ao longo de todo
    # o enlace. É apenas diagnóstico; não representa a atenuação excedida por uma
    # percentagem do tempo nem substitui o cálculo de disponibilidade da ITU-R P.530.
    atenuacao_chuva_db = gamma * distancia_m / 1000.0
    margem_restante_db = MARGEM_DESVANECIMENTO_DB - atenuacao_chuva_db
    chuva_atende = margem_restante_db >= 0  # informativo, não elimina o enlace

    return {
        "visada_livre": visada_livre, "fresnel_livre": fresnel_livre,
        "chuva_atende": chuva_atende, "viavel": visada_livre and fresnel_livre,
        "folga_minima_m": float(np.min(folga[interior])),
        "folga_fresnel_minima_m": float(np.min(folga_fresnel[interior])),
        "k": k, "alfa": alfa, "gamma_db_km": gamma,
        "atenuacao_chuva_db": atenuacao_chuva_db, "margem_restante_db": margem_restante_db,
        "distancias_m": distancias_m, "altitudes_m": altitudes_m,
        "linha_visada_m": linha_visada, "terreno_efetivo_m": terreno_efetivo,
        "raio_fresnel_m": raio_fresnel, "folga_fresnel_m": folga_fresnel,
    }


def limitar_01(valor):
    return min(1.0, max(0.0, valor))


def pontuar_tecnologia(dados, custo_maximo, latencia_maxima):
    if dados["capacidade_mbps"] < DEMANDA_CAPACIDADE_MBPS:
        return None, {"motivo": "Capacidade inferior à demanda mínima."}
    # Escalas normalizadas a partir das alternativas deste cenário.
    scores = {
        "custo": limitar_01(dados["custo"] / max(custo_maximo, 1e-12)),
        "latencia": limitar_01(dados["latencia_ms"] / max(latencia_maxima, 1e-12)),
        "disponibilidade": limitar_01(
            (100.0 - dados["disponibilidade"])
            / (100.0 - DISPONIBILIDADE_ALVO_PERCENTUAL)
        ),
        "capacidade": 1.0 / max(1.0, dados["capacidade_mbps"] / DEMANDA_CAPACIDADE_MBPS),
    }
    return sum(PESOS[chave] * scores[chave] for chave in PESOS), scores


def comparar_tecnologias(distancia_km, micro):
    comprimento_fibra = distancia_km * FATOR_ROTA_FIBRA
    # Latência de propagação: luz na fibra ~200.000 km/s; no ar ~299.792 km/s.
    # Atrasos fixos de equipamento são hipóteses editáveis e não são medições reais.
    latencia_fibra_ms = comprimento_fibra / 200000.0 * 1000.0 + ATRASO_EQUIPAMENTO_FIBRA_MS
    latencia_microondas_ms = distancia_km / 299792.458 * 1000.0 + ATRASO_EQUIPAMENTO_MICROONDAS_MS
    alternativas = {
        "Fibra óptica": {
            "comprimento_km": comprimento_fibra,
            "custo": CUSTO_FIXO_FIBRA + comprimento_fibra * CUSTO_FIBRA_POR_KM,
            "latencia_ms": latencia_fibra_ms,
            "disponibilidade": DISPONIBILIDADE_FIBRA_PERCENTUAL,
            "capacidade_mbps": CAPACIDADE_FIBRA_MBPS,
            "viavel": True,
            "restricao": "Viável no modelo simplificado; não foram modelados obstáculos civis ou infraestrutura existente.",
        },
        "Micro-ondas": {
            "comprimento_km": distancia_km,
            "custo": CUSTO_FIXO_MICROONDAS + distancia_km * CUSTO_MICROONDAS_POR_KM,
            "latencia_ms": latencia_microondas_ms,
            "disponibilidade": DISPONIBILIDADE_MICROONDAS_PERCENTUAL,
            "capacidade_mbps": CAPACIDADE_MICROONDAS_MBPS,
            "viavel": micro["viavel"],
            "restricao": "Atende aos critérios geométricos e à margem simplificada de chuva." if micro["viavel"] else "Não atende à visada, à zona de Fresnel ou à margem simplificada de chuva.",
        },
    }
    custos_viaveis = [d["custo"] for d in alternativas.values() if d["viavel"]]
    latencias_viaveis = [d["latencia_ms"] for d in alternativas.values() if d["viavel"]]
    custo_maximo = max(custos_viaveis, default=1.0)
    latencia_maxima = max(latencias_viaveis, default=1.0)
    for dados in alternativas.values():
        if not dados["viavel"]:
            dados["pontuacao"], dados["scores"] = None, None
        else:
            dados["pontuacao"], dados["scores"] = pontuar_tecnologia(
                dados, custo_maximo, latencia_maxima
            )
    elegiveis = {n: d for n, d in alternativas.items() if d["pontuacao"] is not None}
    if not elegiveis:
        recomendacao = "Nenhuma alternativa atende aos critérios configurados."
    else:
        melhor = min(elegiveis, key=lambda nome: elegiveis[nome]["pontuacao"])
        recomendacao = f"{melhor}, segundo os parâmetros e pesos desta simulação."
    return alternativas, recomendacao


def montar_relatorio(site_a, site_b, distancia_m, altitudes, micro, alternativas, recomendacao):
    linhas = [
        "SISTEMA DE APOIO À DECISÃO — ANÁLISE DE ENLACE",
        "=" * 58,
        f"Origem: {site_a['nome']} | Destino: {site_b['nome']}",
        f"Site A: latitude {site_a['latitude']:.6f}, longitude {site_a['longitude']:.6f}, antena {site_a['altura_antena_m']:.1f} m",
        f"Site B: latitude {site_b['latitude']:.6f}, longitude {site_b['longitude']:.6f}, antena {site_b['altura_antena_m']:.1f} m",
        f"Distância geográfica: {distancia_m / 1000:.2f} km",
        "",
        "PERFIL DO TERRENO (dados consultados via Open-Meteo)",
        f"Altitude na origem: {altitudes[0]:.1f} m",
        f"Altitude no destino: {altitudes[-1]:.1f} m",
        f"Altitude mínima amostrada: {np.min(altitudes):.1f} m",
        f"Altitude máxima amostrada: {np.max(altitudes):.1f} m",
        "",
        "ANÁLISE DE MICRO-ONDAS",
        f"Frequência: {FREQUENCIA_GHZ:.2f} GHz | Polarização: {POLARIZACAO}",
        f"Linha de visada livre no modelo: {'Sim' if micro['visada_livre'] else 'Não'}",
        f"60% da primeira zona de Fresnel livre: {'Sim' if micro['fresnel_livre'] else 'Não'}",
        f"Folga mínima para o terreno: {micro['folga_minima_m']:.2f} m",
        f"Folga mínima após considerar 60% de Fresnel: {micro['folga_fresnel_minima_m']:.2f} m",
        f"Cenário de chuva: {TAXA_CHUVA_MM_H:.1f} mm/h",
        f"Coeficiente k (ITU-R P.838-3): {micro['k']:.6g}",
        f"Expoente alfa (ITU-R P.838-3): {micro['alfa']:.4f}",
        f"Atenuação específica estimada: {micro['gamma_db_km']:.3f} dB/km",
        f"Atenuação de chuva no limite simplificado (chuva uniforme em todo o enlace): {micro['atenuacao_chuva_db']:.2f} dB",
        f"Margem restante nesse limite simplificado: {micro['margem_restante_db']:.2f} dB",
        "ATENÇÃO: a atenuação total é um limite simplificado para cenário de chuva uniforme; não é previsão estatística de disponibilidade. Ela não é usada isoladamente para reprovar o enlace.",
        "Para disponibilidade real, obter R0.01 local e implementar o procedimento ITU-R P.530 com parâmetros climáticos adequados.",
        "",
        "COMPARAÇÃO MULTICRITÉRIO (menor pontuação é melhor)",
    ]
    for nome, d in alternativas.items():
        linhas.extend([
            "", nome,
            f"  Comprimento estimado: {d['comprimento_km']:.2f} km",
            f"  Custo estimado do cenário: R$ {d['custo'] * 1000:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
            f"  Latência estimada (propagação + atraso de equipamento assumido): {d['latencia_ms']:.4f} ms",
            f"  Disponibilidade configurada: {d['disponibilidade']:.3f}%",
            f"  Capacidade configurada: {d['capacidade_mbps']:.0f} Mbps",
            f"  Viabilidade: {d['restricao']}",
            f"  Pontuação: {'não elegível' if d['pontuacao'] is None else f'{d['pontuacao']:.4f}'}",
        ])
        if d["scores"] is not None:
            linhas.append(f"  Critérios normalizados: {d['scores']}")
    linhas.extend([
        "", "RECOMENDAÇÃO", recomendacao, "",
        "Nota: custos em reais são estimativas baseadas nos coeficientes hipotéticos configurados, não cotações comerciais; capacidade e disponibilidade também são parâmetros de cenário, não garantias reais.",
        "Os pesos são iguais como ponto de partida e devem ser avaliados por análise de sensibilidade.",
        "Fontes e metodologia: consulte Ajuda > Sobre o sistema.",
        "Resultados preliminares; não substituem levantamento de campo nem projeto executivo.",
    ])
    return "\n".join(linhas)


class AplicativoBackhaul:
    def __init__(self, root):
        self.root = root
        self.root.title("Sistema de Apoio à Decisão para Backhaul")
        self.root.geometry("720x470")
        self.root.minsize(650, 430)
        self._configurar_estilo()
        barra_menu = tk.Menu(root)
        menu_ajuda = tk.Menu(barra_menu, tearoff=0)
        menu_ajuda.add_command(label="Sobre o sistema", command=self._sobre_sistema)
        barra_menu.add_cascade(label="Ajuda", menu=menu_ajuda)
        root.configure(menu=barra_menu)
        self._tela_inicial()

    def _sobre_sistema(self):
        janela = tk.Toplevel(self.root)
        janela.title("Sobre o sistema, parâmetros e fontes")
        janela.geometry("820x680")
        janela.minsize(650, 500)
        quadro = ttk.Frame(janela, padding=16)
        quadro.pack(fill="both", expand=True)

        ttk.Label(quadro, text="Sobre o sistema", style="Title.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(
            quadro,
            text="Sistema de Apoio à Decisão para Planejamento de Backhaul em Redes Móveis",
            font=("Segoe UI", 11, "bold"), wraplength=760, justify="left"
        ).pack(anchor="w", pady=(0, 6))
        ttk.Label(
            quadro,
            text="Desenvolvido por Fabielly Rezende\nTrabalho de Conclusão de Curso (TCC) — Engenharia da Computação\nUniversidade Veiga de Almeida (UVA)",
            justify="left"
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(
            quadro,
            text="Finalidade: protótipo acadêmico para análise preliminar de enlaces de backhaul, comparando fibra óptica e micro-ondas por estimativas geográficas, critérios técnicos e análise multicritério. Os resultados dependem das hipóteses e dos parâmetros abaixo; não substituem levantamento de campo nem projeto executivo.",
            wraplength=760, justify="left"
        ).pack(anchor="w", pady=(0, 10))

        abas = ttk.Notebook(quadro)
        abas.pack(fill="both", expand=True)
        aba_parametros = ttk.Frame(abas, padding=8)
        aba_fontes = ttk.Frame(abas, padding=8)
        abas.add(aba_parametros, text="Parâmetros e hipóteses")
        abas.add(aba_fontes, text="Referências e fontes")

        parametros = tk.Text(aba_parametros, wrap="word", font=("Consolas", 10), padx=10, pady=8)
        barra_parametros = ttk.Scrollbar(aba_parametros, orient="vertical", command=parametros.yview)
        parametros.configure(yscrollcommand=barra_parametros.set)
        barra_parametros.pack(side="right", fill="y")
        parametros.pack(side="left", fill="both", expand=True)
        parametros.insert("1.0", """PARÂMETROS DO CENÁRIO DE SIMULAÇÃO

Enlace de micro-ondas
• Frequência: 18 GHz
• Polarização: horizontal (H)
• Taxa de chuva configurada: 50 mm/h
• Margem de desvanecimento: 25 dB
• Fator de raio terrestre efetivo: 4/3
• Zona de Fresnel considerada: 60% da primeira zona
• Perfil de elevação: 100 pontos consultados ao longo do percurso

Estimativa de fibra óptica
• Fator de rota: 1,20 (estimativa inicial de percurso 20% maior que a distância geográfica; não representa rota real medida)

Custos estimados em reais (valores internos em milhares de R$)
• Fibra óptica: custo fixo R$ 15.000,00 + R$ 12.000,00 por km estimado
• Micro-ondas: custo fixo R$ 20.000,00 + R$ 1.500,00 por km
• São estimativas demonstrativas, não preços de mercado nem cotações; precisam ser calibradas com cotações e condições locais.

Capacidade e demanda do cenário
• Demanda mínima: 500 Mbps
• Perfil de fibra óptica: 10.000 Mbps (10 Gbps)
• Perfil de micro-ondas: 1.000 Mbps (1 Gbps)
• São perfis de referência configurados no código, não limites universais das tecnologias.

Latência estimada
• Atraso fixo de equipamento assumido: 0,5 ms para cada tecnologia
• Propagação estimada pela distância e pela velocidade aproximada de propagação
• Os atrasos de equipamento são hipóteses, não medições nem valores de fichas técnicas específicas.

Disponibilidade e pontuação multicritério
• Meta de disponibilidade: 99,90%
• Disponibilidade configurada para fibra: 99,95%
• Disponibilidade configurada para micro-ondas: 99,90%
• Pesos: custo 25%, latência 25%, disponibilidade 25% e capacidade 25%
• Os pesos iguais são um ponto de partida e devem ser avaliados por análise de sensibilidade.
• Os valores de disponibilidade são metas de cenário; o protótipo não calcula disponibilidade real do enlace.

Limitações importantes
• A avaliação do terreno não identifica edifícios, vegetação ou todos os obstáculos locais.
• O modelo de chuva é simplificado e não substitui o procedimento de disponibilidade da ITU-R P.530.
• A comparação econômica apresenta estimativas em reais calculadas a partir de coeficientes hipotéticos; não equivale a orçamento ou cotação comercial.
""")
        parametros.configure(state="disabled")

        fontes = tk.Text(aba_fontes, wrap="word", font=("Segoe UI", 10), padx=10, pady=8)
        barra_fontes = ttk.Scrollbar(aba_fontes, orient="vertical", command=fontes.yview)
        fontes.configure(yscrollcommand=barra_fontes.set)
        barra_fontes.pack(side="right", fill="y")
        fontes.pack(side="left", fill="both", expand=True)
        fontes.insert("1.0", """ITU-R P.838-3 — modelo de atenuação específica por chuva:
https://www.itu.int/rec/R-REC-P.838-3-200503-I/en

ITU-R P.530 — propagação e disponibilidade de enlaces terrestres em linha de visada:
https://www.itu.int/rec/R-REC-P.530/en

Open-Meteo Elevation API — consulta de elevação do terreno:
https://open-meteo.com/en/docs/elevation-api

Estudo sobre custos de backhaul:
https://link.springer.com/article/10.1007/s11107-016-0676-6

Observação: as referências embasam modelos e conceitos, mas não significam que todos os valores de cenário deste protótipo tenham sido obtidos diretamente dessas fontes. Os coeficientes econômicos, perfis de capacidade, metas de disponibilidade e pesos estão explicitamente configurados como hipóteses de simulação.
""")
        fontes.configure(state="disabled")
        ttk.Label(quadro, text="Protótipo acadêmico; parâmetros simplificados e resultados preliminares.",
                  foreground="#666666").pack(anchor="w", pady=(8, 0))
        ttk.Button(quadro, text="Fechar", command=janela.destroy).pack(anchor="e", pady=(6, 0))

    def _configurar_estilo(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Title.TLabel", font=("Segoe UI", 19, "bold"))
        style.configure("Subtitle.TLabel", font=("Segoe UI", 10))
        style.configure("Choice.TButton", font=("Segoe UI", 12, "bold"), padding=14)
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), padding=8)

    def _tela_inicial(self):
        for child in self.root.winfo_children():
            child.destroy()
        frame = ttk.Frame(self.root, padding=30)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Planejamento de Backhaul", style="Title.TLabel").pack(pady=(20, 8))
        ttk.Label(frame, text="Sistema de Apoio à Decisão para Redes Móveis", style="Subtitle.TLabel").pack(pady=(0, 30))
        ttk.Button(frame, text="1  ·  Análise de enlace\nFibra óptica × Micro-ondas", style="Choice.TButton",
                   command=self._tela_entrada).pack(fill="x", pady=8, ipady=8)
        ttk.Button(frame, text="2  ·  Planejamento por grafos\nMúltiplos sites e algoritmo de Dijkstra",
                   style="Choice.TButton", command=self._opcao_grafos).pack(fill="x", pady=8, ipady=8)
        ttk.Button(frame, text="Sobre o sistema e fontes", command=self._sobre_sistema).pack(pady=(12, 0))
        ttk.Label(frame, text="Rotas candidatas por distância geográfica; não representam enlaces confirmados.",
                  foreground="#666666", wraplength=560).pack(pady=(6, 0))

    def _opcao_grafos(self):
        """Abre o planejador de rota entre ERBs da mesma operadora."""
        janela = tk.Toplevel(self.root)
        janela.title("Planejamento por grafos — Dijkstra")
        janela.geometry("1120x760")
        janela.minsize(900, 620)
        janela.transient(self.root)

        dados = {"sites": [], "caminho": None, "grafo": None, "distancias": None}
        topo = ttk.Frame(janela, padding=14)
        topo.pack(fill="x")
        ttk.Label(topo, text="Planejamento de rota entre ERBs", style="Title.TLabel").pack(anchor="w")
        ttk.Label(topo, text=("Selecione uma operadora e duas estações. O algoritmo minimiza a distância acumulada "
                             "em um grafo de conexões candidatas."), wraplength=1000).pack(anchor="w", pady=(4, 10))

        arquivo_var = tk.StringVar(value=os.path.join(os.path.dirname(os.path.abspath(__file__)), "ERBs_Jul26.xlsx"))
        linha_arquivo = ttk.Frame(topo)
        linha_arquivo.pack(fill="x", pady=(4, 0))
        ttk.Label(linha_arquivo, text="Planilha de ERBs:").pack(side="left")
        arquivo_entry = ttk.Entry(linha_arquivo, textvariable=arquivo_var, width=85)
        arquivo_entry.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(linha_arquivo, text="Escolher arquivo...", command=lambda: selecionar_e_carregar()).pack(side="left", padx=4)
        ttk.Button(linha_arquivo, text="Carregar planilha", command=lambda: carregar_planilha()).pack(side="left", padx=4)

        filtros = ttk.LabelFrame(janela, text="Filtros e parâmetros do grafo", padding=10)
        filtros.pack(fill="x", padx=14, pady=(0, 10))
        uf_var = tk.StringVar()
        municipio_var = tk.StringVar()
        operadora_var = tk.StringVar()
        origem_var = tk.StringVar()
        destino_var = tk.StringVar()
        vizinhos_var = tk.StringVar(value="5")
        alcance_var = tk.StringVar(value="30")
        ttk.Label(filtros, text="UF").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        uf_combo = ttk.Combobox(filtros, textvariable=uf_var, state="readonly", width=8)
        uf_combo.grid(row=0, column=1, sticky="ew", padx=4, pady=4)
        ttk.Label(filtros, text="Município").grid(row=0, column=2, sticky="w", padx=4, pady=4)
        municipio_combo = ttk.Combobox(filtros, textvariable=municipio_var, state="readonly", width=22)
        municipio_combo.grid(row=0, column=3, sticky="ew", padx=4, pady=4)
        ttk.Label(filtros, text="Operadora").grid(row=0, column=4, sticky="w", padx=4, pady=4)
        operadora_combo = ttk.Combobox(filtros, textvariable=operadora_var, state="readonly", width=16)
        operadora_combo.grid(row=0, column=5, sticky="ew", padx=4, pady=4)
        ttk.Label(filtros, text="Vizinhos por ERB").grid(row=1, column=0, sticky="w", padx=4, pady=4)
        vizinhos_spin = ttk.Spinbox(filtros, from_=1, to=20, textvariable=vizinhos_var, width=7)
        vizinhos_spin.grid(row=1, column=1, sticky="w", padx=4, pady=4)
        ttk.Label(filtros, text="Alcance máximo (km)").grid(row=1, column=2, sticky="w", padx=4, pady=4)
        alcance_entry = ttk.Entry(filtros, textvariable=alcance_var, width=10)
        alcance_entry.grid(row=1, column=3, sticky="w", padx=4, pady=4)
        ttk.Button(filtros, text="Atualizar lista de ERBs", command=lambda: atualizar_sites()).grid(row=1, column=4, columnspan=2, sticky="ew", padx=4, pady=4)
        for c in (1, 3, 5): filtros.columnconfigure(c, weight=1)

        selecao = ttk.LabelFrame(janela, text="Estações de origem e destino", padding=10)
        selecao.pack(fill="x", padx=14, pady=(0, 10))
        ttk.Label(selecao, text="Origem").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        origem_combo = ttk.Combobox(selecao, textvariable=origem_var, state="readonly", width=54)
        origem_combo.grid(row=0, column=1, sticky="ew", padx=4, pady=4)
        ttk.Label(selecao, text="Destino").grid(row=0, column=2, sticky="w", padx=4, pady=4)
        destino_combo = ttk.Combobox(selecao, textvariable=destino_var, state="readonly", width=54)
        destino_combo.grid(row=0, column=3, sticky="ew", padx=4, pady=4)
        ttk.Button(selecao, text="Calcular rota mais curta", style="Primary.TButton", command=lambda: calcular_rota()).grid(row=0, column=4, padx=8, pady=4)
        selecao.columnconfigure(1, weight=1); selecao.columnconfigure(3, weight=1)

        corpo = ttk.Panedwindow(janela, orient="horizontal")
        corpo.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        painel_texto = ttk.Frame(corpo, padding=4)
        painel_grafico = ttk.Frame(corpo, padding=4)
        corpo.add(painel_texto, weight=1); corpo.add(painel_grafico, weight=2)
        resultado = tk.Text(painel_texto, wrap="word", font=("Consolas", 9), width=42, padx=8, pady=8)
        scroll = ttk.Scrollbar(painel_texto, orient="vertical", command=resultado.yview)
        resultado.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y"); resultado.pack(side="left", fill="both", expand=True)
        figura = Figure(figsize=(6.5, 5), dpi=100)
        eixo = figura.add_subplot(111)
        eixo.set_title("A rota aparecerá aqui")
        eixo.set_xlabel("Longitude"); eixo.set_ylabel("Latitude"); eixo.grid(True, alpha=0.25)
        canvas = FigureCanvasTkAgg(figura, master=painel_grafico)
        canvas.draw(); canvas.get_tk_widget().pack(fill="both", expand=True)
        ttk.Label(janela, text=("Importante: as linhas são conexões candidatas geradas por proximidade, não enlaces reais comprovados. "
                                "A distância é geográfica e não representa comprimento de cabo ou rota física."),
                  foreground="#666666", wraplength=1050).pack(anchor="w", padx=16, pady=(0, 10))

        def selecionar_e_carregar():
            caminho = filedialog.askopenfilename(
                parent=janela,
                title="Escolha a planilha de ERBs",
                filetypes=[("Planilhas Excel", "*.xlsx *.xlsm"), ("Todos os arquivos", "*.*")]
            )
            if caminho:
                arquivo_var.set(caminho)
                carregar_planilha()

        def carregar_planilha():
            caminho = arquivo_var.get().strip()
            if not os.path.isfile(caminho):
                messagebox.showerror("Planilha não encontrada", "Selecione o arquivo ERBs_Jul26.xlsx.", parent=janela); return
            try:
                wb = load_workbook(caminho, read_only=True, data_only=True)
                ws = wb["Planilha1"] if "Planilha1" in wb.sheetnames else wb[wb.sheetnames[0]]
                linhas = ws.iter_rows(values_only=True)
                cabecalhos = next(linhas)
                indices = {str(v).strip(): i for i, v in enumerate(cabecalhos) if v is not None}
                obrigatorias = ["Número Estação", "Operadora", "SiglaUf", "MUN", "Latitude", "Longitude"]
                faltantes = [c for c in obrigatorias if c not in indices]
                if faltantes: raise ValueError("Colunas ausentes: " + ", ".join(faltantes))
                sites = []
                for linha in linhas:
                    try:
                        lat, lon = float(linha[indices["Latitude"]]), float(linha[indices["Longitude"]])
                        numero = linha[indices["Número Estação"]]
                        operadora = str(linha[indices["Operadora"]] or "").strip().upper()
                        uf = str(linha[indices["SiglaUf"]] or "").strip().upper()
                        municipio = str(linha[indices["MUN"]] or "").strip()
                        if numero is None or not operadora or not uf or not municipio: continue
                        sites.append({"id": str(numero).strip().removesuffix(".0"), "operadora": operadora,
                                      "uf": uf, "municipio": municipio, "latitude": lat, "longitude": lon,
                                      "bairro": str(linha[indices["Bairro"]] or "").strip() if "Bairro" in indices else "",
                                      "logradouro": str(linha[indices["Logradouro"]] or "").strip() if "Logradouro" in indices else ""})
                    except (TypeError, ValueError, IndexError):
                        continue
                wb.close()
                if not sites: raise ValueError("Nenhuma ERB válida foi encontrada na planilha.")
                dados["sites"] = sites
                ufs = sorted({s["uf"] for s in sites})
                uf_combo["values"] = ufs
                if ufs: uf_var.set(ufs[0])
                operadoras = sorted({s["operadora"] for s in sites})
                operadora_combo["values"] = operadoras
                if operadoras: operadora_var.set("VIVO" if "VIVO" in operadoras else operadoras[0])
                atualizar_municipios()
                resultado.delete("1.0", "end")
                resultado.insert("end", f"Planilha carregada: {len(sites):,} ERBs.\nSelecione UF, município e operadora para começar.\n".replace(",", "."))
            except Exception as erro:
                messagebox.showerror("Erro ao carregar planilha", str(erro), parent=janela)

        def atualizar_municipios(*_):
            uf = uf_var.get()
            municipios = sorted({s["municipio"] for s in dados["sites"] if s["uf"] == uf}, key=str.casefold)
            municipio_combo["values"] = municipios
            if municipios:
                municipio_var.set(municipios[0])
            else:
                municipio_var.set("")
            atualizar_sites()

        def atualizar_sites(*_):
            if not dados["sites"]: return
            uf, municipio, operadora = uf_var.get(), municipio_var.get(), operadora_var.get()
            filtrados = [s for s in dados["sites"] if s["uf"] == uf and s["municipio"] == municipio and s["operadora"] == operadora]
            dados["filtrados"] = filtrados
            escolhas = [f"{s['id']} — {s['logradouro'] or s['bairro'] or 'Endereço não informado'} ({s['latitude']:.5f}, {s['longitude']:.5f})" for s in filtrados]
            origem_combo["values"] = escolhas; destino_combo["values"] = escolhas
            origem_var.set(escolhas[0] if escolhas else "")
            destino_var.set(escolhas[-1] if len(escolhas) > 1 else (escolhas[0] if escolhas else ""))
            resultado.delete("1.0", "end")
            resultado.insert("end", f"ERBs disponíveis para os filtros atuais: {len(filtrados)}\n\n" +
                             ("Escolha origem e destino.\n" if len(filtrados) > 1 else "São necessárias pelo menos duas ERBs da operadora nesse município.\n"))

        def calcular_rota():
            filtrados = dados.get("filtrados", [])
            if len(filtrados) < 2:
                messagebox.showwarning("ERBs insuficientes", "O filtro precisa retornar pelo menos duas ERBs.", parent=janela); return
            mapa = {f"{s['id']} — {s['logradouro'] or s['bairro'] or 'Endereço não informado'} ({s['latitude']:.5f}, {s['longitude']:.5f})": s for s in filtrados}
            if origem_var.get() not in mapa or destino_var.get() not in mapa:
                messagebox.showwarning("Seleção inválida", "Selecione as ERBs de origem e destino.", parent=janela); return
            origem, destino = mapa[origem_var.get()], mapa[destino_var.get()]
            if origem["id"] == destino["id"]:
                messagebox.showwarning("Seleção inválida", "Origem e destino devem ser ERBs diferentes.", parent=janela); return
            try:
                k = int(vizinhos_var.get()); alcance = float(alcance_var.get().replace(",", "."))
                if k < 1 or k > 20 or alcance <= 0: raise ValueError
            except ValueError:
                messagebox.showerror("Parâmetros inválidos", "Vizinhos deve ser de 1 a 20 e alcance máximo deve ser maior que zero.", parent=janela); return
            geod = Geod(ellps="WGS84")
            # Grafo não direcionado: cada ERB se conecta aos k vizinhos mais próximos dentro do alcance.
            adj = {s["id"]: {} for s in filtrados}
            por_id = {s["id"]: s for s in filtrados}
            for site in filtrados:
                viz = []
                for outro in filtrados:
                    if site["id"] == outro["id"]: continue
                    _, _, metros = geod.inv(site["longitude"], site["latitude"], outro["longitude"], outro["latitude"])
                    km = metros / 1000.0
                    if 0 < km <= alcance: viz.append((km, outro["id"]))
                viz.sort()
                for km, outro_id in viz[:k]:
                    adj[site["id"]][outro_id] = km
                    adj[outro_id][site["id"]] = km
            # Dijkstra: os pesos são apenas distância geográfica entre coordenadas.
            dist = {sid: math.inf for sid in adj}; anterior = {}
            dist[origem["id"]] = 0.0
            fila = [(0.0, origem["id"])]
            while fila:
                custo_atual, atual = heapq.heappop(fila)
                if custo_atual > dist[atual]: continue
                if atual == destino["id"]: break
                for vizinho, peso in adj[atual].items():
                    nova = custo_atual + peso
                    if nova < dist[vizinho]:
                        dist[vizinho] = nova; anterior[vizinho] = atual
                        heapq.heappush(fila, (nova, vizinho))
            resultado.delete("1.0", "end")
            eixo.clear()
            if math.isinf(dist[destino["id"]]):
                resultado.insert("end", "Nenhuma rota encontrada.\n\nO grafo ficou desconectado com os parâmetros atuais. Tente aumentar o alcance máximo ou o número de vizinhos.\n\nIsso não comprova ausência de infraestrutura real; é uma limitação do grafo candidato.")
                eixo.set_title("Nenhuma rota no grafo candidato"); eixo.set_xlabel("Longitude"); eixo.set_ylabel("Latitude"); eixo.grid(True, alpha=0.25)
                canvas.draw(); return
            caminho_ids = [destino["id"]]
            while caminho_ids[-1] != origem["id"]: caminho_ids.append(anterior[caminho_ids[-1]])
            caminho_ids.reverse()
            rota = [por_id[sid] for sid in caminho_ids]
            resultado.insert("end", "ROTA DE MENOR DISTÂNCIA NO GRAFO\n")
            resultado.insert("end", f"Operadora: {operadora_var.get()}\nMunicípio/UF: {municipio_var.get()}/{uf_var.get()}\n")
            resultado.insert("end", f"ERBs na rota: {len(rota)}\nDistância acumulada: {dist[destino['id']]:.2f} km\n\nTRECHOS CANDIDATOS\n")
            for i, site in enumerate(rota):
                resultado.insert("end", f"{i+1}. ERB {site['id']} — {site['logradouro'] or site['bairro'] or 'Endereço não informado'}\n")
                if i < len(rota)-1:
                    proxima = rota[i+1]
                    km = adj[site["id"]][proxima["id"]]
                    resultado.insert("end", f"   ↓ {km:.2f} km até ERB {proxima['id']}\n")
            resultado.insert("end", "\nLIMITAÇÕES\n")
            resultado.insert("end", "• As arestas são geradas por proximidade, não são enlaces comprovados.\n• A distância é geodésica, não comprimento de cabo nem rota viária.\n• O grafo considera somente ERBs da operadora e município selecionados.\n")
            # Mostrar todas as ERBs filtradas e destacar a rota escolhida.
            eixo.scatter([s["longitude"] for s in filtrados], [s["latitude"] for s in filtrados], s=16, alpha=0.45, label="ERBs filtradas")
            for sid, vizinhos in adj.items():
                for vid in vizinhos:
                    if sid < vid:
                        a, b = por_id[sid], por_id[vid]
                        eixo.plot([a["longitude"], b["longitude"]], [a["latitude"], b["latitude"]], linewidth=0.6, alpha=0.15)
            eixo.plot([s["longitude"] for s in rota], [s["latitude"] for s in rota], marker="o", linewidth=2.5, label="Rota calculada")
            eixo.scatter([origem["longitude"]], [origem["latitude"]], marker="s", s=80, label="Origem")
            eixo.scatter([destino["longitude"]], [destino["latitude"]], marker="*", s=130, label="Destino")
            eixo.set_title(f"Rota candidata — {dist[destino['id']]:.2f} km")
            eixo.set_xlabel("Longitude"); eixo.set_ylabel("Latitude"); eixo.grid(True, alpha=0.25); eixo.legend(fontsize=8)
            figura.tight_layout(); canvas.draw()
            dados["caminho"] = rota; dados["grafo"] = adj; dados["distancias"] = dist

        def atualizar_municipios_evento(*args):
            atualizar_municipios()

        uf_combo.bind("<<ComboboxSelected>>", atualizar_municipios_evento)
        municipio_combo.bind("<<ComboboxSelected>>", lambda *_: atualizar_sites())
        operadora_combo.bind("<<ComboboxSelected>>", lambda *_: atualizar_sites())
        if os.path.isfile(arquivo_var.get()):
            carregar_planilha()

    def _selecionar_planilha_grafo(self, variavel):
        caminho = filedialog.askopenfilename(
            parent=self.root, title="Selecionar planilha de ERBs",
            filetypes=[("Planilhas Excel", "*.xlsx *.xlsm"), ("Todos os arquivos", "*.*")]
        )
        if caminho:
            variavel.set(caminho)

    def _tela_entrada(self):
        janela = tk.Toplevel(self.root)
        janela.title("Dados dos sites — Análise de enlace")
        janela.geometry("620x490")
        janela.transient(self.root)
        janela.grab_set()
        outer = ttk.Frame(janela, padding=22)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Informe os dados dos sites", style="Title.TLabel").pack(anchor="w", pady=(0, 5))
        ttk.Label(outer, text="Use coordenadas decimais; alturas em metros.").pack(anchor="w", pady=(0, 15))

        campos = {}
        quadro = ttk.Frame(outer)
        quadro.pack(fill="x", expand=True)
        ttk.Label(quadro, text="Parâmetro", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w", padx=5, pady=5)
        ttk.Label(quadro, text="Site A (origem)", font=("Segoe UI", 9, "bold")).grid(row=0, column=1, padx=5, pady=5)
        ttk.Label(quadro, text="Site B (destino)", font=("Segoe UI", 9, "bold")).grid(row=0, column=2, padx=5, pady=5)
        linhas = [
            ("Latitude", "latitude", "-22.9068", "-22.9707"),
            ("Longitude", "longitude", "-43.1729", "-43.1823"),
            ("Altura da antena (m)", "altura_antena_m", "30", "30"),
        ]
        for i, (rotulo, chave, valor_a, valor_b) in enumerate(linhas, start=1):
            ttk.Label(quadro, text=rotulo).grid(row=i, column=0, sticky="w", padx=5, pady=9)
            for col, valor, sufixo in ((1, valor_a, "a"), (2, valor_b, "b")):
                var = tk.StringVar(value=valor)
                entry = ttk.Entry(quadro, textvariable=var, width=20)
                entry.grid(row=i, column=col, sticky="ew", padx=5, pady=9)
                campos[f"{chave}_{sufixo}"] = var
        quadro.columnconfigure(1, weight=1)
        quadro.columnconfigure(2, weight=1)
        ttk.Label(outer, text="A chuva usa coeficientes ITU-R P.838-3. O perfil de custo é um índice relativo ilustrativo (não é preço em reais); capacidades e metas de disponibilidade são configuráveis. Consulte as fontes e hipóteses no relatório.",
                  wraplength=560, foreground="#666666").pack(anchor="w", pady=(10, 15))

        botoes = ttk.Frame(outer)
        botoes.pack(fill="x", pady=(5, 0))
        ttk.Button(botoes, text="Voltar", command=janela.destroy).pack(side="left")
        ttk.Button(botoes, text="Executar análise", style="Primary.TButton",
                   command=lambda: self._executar_analise(janela, campos)).pack(side="right")

    def _executar_analise(self, janela_entrada, campos):
        try:
            site_a = {
                "nome": "Site A", "latitude": float(campos["latitude_a"].get().replace(",", ".")),
                "longitude": float(campos["longitude_a"].get().replace(",", ".")),
                "altura_antena_m": float(campos["altura_antena_m_a"].get().replace(",", ".")),
            }
            site_b = {
                "nome": "Site B", "latitude": float(campos["latitude_b"].get().replace(",", ".")),
                "longitude": float(campos["longitude_b"].get().replace(",", ".")),
                "altura_antena_m": float(campos["altura_antena_m_b"].get().replace(",", ".")),
            }
            validar_site(site_a)
            validar_site(site_b)
            if (site_a["latitude"], site_a["longitude"]) == (site_b["latitude"], site_b["longitude"]):
                raise ValueError("Os sites A e B precisam ter coordenadas diferentes.")
        except ValueError as erro:
            messagebox.showerror("Verifique os dados", f"Confira os campos informados.\n\nDetalhes: {erro}", parent=janela_entrada)
            return

        janela_entrada.configure(cursor="watch")
        janela_entrada.update_idletasks()
        try:
            distancia_m, distancias_m, altitudes = obter_perfil_online(site_a, site_b)
            micro = analisar_microondas(distancia_m, distancias_m, altitudes, site_a, site_b)
            alternativas, recomendacao = comparar_tecnologias(distancia_m / 1000.0, micro)
            relatorio = montar_relatorio(site_a, site_b, distancia_m, altitudes, micro, alternativas, recomendacao)
        except (ValueError, RuntimeError) as erro:
            messagebox.showerror("Não foi possível concluir a análise", str(erro), parent=janela_entrada)
            return
        except Exception as erro:
            messagebox.showerror("Erro inesperado", f"Ocorreu um erro durante a análise:\n{erro}", parent=janela_entrada)
            return
        finally:
            try:
                janela_entrada.configure(cursor="")
            except tk.TclError:
                pass

        self._mostrar_resultados(site_a, site_b, distancia_m, altitudes, micro, relatorio, recomendacao)
        # Fecha a janela modal de coordenadas após uma análise concluída.
        try:
            janela_entrada.grab_release()
        except tk.TclError:
            pass
        janela_entrada.destroy()

    def _exportar_relatorio_pdf(self, relatorio, figura, janela_resultados):
        """Exporta o relatório técnico e o gráfico do enlace para um arquivo PDF."""
        caminho = filedialog.asksaveasfilename(
            parent=janela_resultados,
            title="Exportar relatório em PDF",
            defaultextension=".pdf",
            filetypes=[("Documento PDF", "*.pdf")],
            initialfile="relatorio_analise_backhaul.pdf",
        )
        if not caminho:
            return

        try:
            from reportlab.lib import colors
            from reportlab.lib.enums import TA_CENTER
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.lib.units import cm
            from reportlab.platypus import (
                SimpleDocTemplate, Paragraph, Spacer, Image, PageBreak, KeepTogether
            )

            documento = SimpleDocTemplate(
                caminho, pagesize=A4,
                rightMargin=1.7 * cm, leftMargin=1.7 * cm,
                topMargin=1.6 * cm, bottomMargin=1.6 * cm,
                title="Relatório de análise de enlace de backhaul",
                author="Sistema de Apoio à Decisão para Planejamento de Backhaul",
            )
            estilos = getSampleStyleSheet()
            estilos.add(ParagraphStyle(
                name="TituloRelatorio", parent=estilos["Title"],
                fontName="Helvetica-Bold", fontSize=16, leading=20,
                alignment=TA_CENTER, textColor=colors.HexColor("#176B5B"),
                spaceAfter=14,
            ))
            estilos.add(ParagraphStyle(
                name="LinhaRelatorio", parent=estilos["BodyText"],
                fontName="Helvetica", fontSize=8.5, leading=11,
                spaceAfter=2, splitLongWords=True,
            ))
            estilos.add(ParagraphStyle(
                name="SecaoRelatorio", parent=estilos["Heading2"],
                fontName="Helvetica-Bold", fontSize=10, leading=13,
                textColor=colors.HexColor("#176B5B"), spaceBefore=7,
                spaceAfter=4,
            ))

            elementos = [
                Paragraph("Relatório de análise de enlace de backhaul", estilos["TituloRelatorio"]),
                Paragraph("Sistema de Apoio à Decisão para Planejamento de Backhaul", estilos["Normal"]),
                Spacer(1, 10),
            ]
            for linha in relatorio.splitlines():
                texto_linha = linha.strip()
                if not texto_linha:
                    elementos.append(Spacer(1, 4))
                elif texto_linha and set(texto_linha) == {"="}:
                    elementos.append(Spacer(1, 2))
                elif texto_linha.isupper() and len(texto_linha) < 65:
                    elementos.append(Paragraph(escape(texto_linha), estilos["SecaoRelatorio"]))
                else:
                    elementos.append(Paragraph(escape(linha), estilos["LinhaRelatorio"]))

            # Inclui o perfil gráfico como página separada para facilitar a leitura.
            imagem_buffer = io.BytesIO()
            figura.savefig(imagem_buffer, format="png", dpi=160, bbox_inches="tight")
            imagem_buffer.seek(0)
            elementos.extend([
                PageBreak(),
                Paragraph("Perfil do terreno e geometria do enlace", estilos["SecaoRelatorio"]),
                Spacer(1, 6),
                Image(imagem_buffer, width=17.2 * cm, height=11.5 * cm, kind="proportional"),
                Spacer(1, 8),
                Paragraph(
                    "Gráfico baseado no perfil de elevação consultado. Resultados preliminares; "
                    "não substituem levantamento de campo nem projeto executivo.",
                    estilos["LinhaRelatorio"],
                ),
            ])
            documento.build(elementos)
            messagebox.showinfo("Exportação concluída", f"O relatório foi salvo em:\n{caminho}", parent=janela_resultados)
        except ImportError:
            messagebox.showerror(
                "Biblioteca necessária",
                "Para exportar em PDF, instale a biblioteca ReportLab executando:\n\npip install reportlab",
                parent=janela_resultados,
            )
        except Exception as erro:
            messagebox.showerror("Falha na exportação", f"Não foi possível gerar o PDF:\n{erro}", parent=janela_resultados)

    def _mostrar_resultados(self, site_a, site_b, distancia_m, altitudes, micro, relatorio, recomendacao):
        janela = tk.Toplevel(self.root)
        janela.title("Resultados — Análise de enlace")
        janela.geometry("1180x760")
        janela.minsize(850, 600)
        # Maximiza a janela de resultados no Windows; fallback mantém o tamanho padrão.
        janela.after(100, lambda: janela.state("zoomed"))
        topo = ttk.Frame(janela, padding=(14, 12, 14, 4))
        topo.pack(fill="x")
        linha_topo = ttk.Frame(topo)
        linha_topo.pack(fill="x")
        identificacao = ttk.Frame(linha_topo)
        identificacao.pack(side="left", fill="x", expand=True)
        ttk.Label(identificacao, text="Resultado da análise de enlace", style="Title.TLabel").pack(anchor="w")
        ttk.Label(identificacao, text=f"{site_a['nome']} → {site_b['nome']}  |  Distância: {distancia_m / 1000:.2f} km").pack(anchor="w", pady=(3, 6))
        recomendacao_curta = recomendacao.split(", segundo os parâmetros")[0].rstrip(".")
        recomendacao_box = ttk.Frame(linha_topo, padding=(18, 8))
        recomendacao_box.pack(side="right", anchor="n", padx=(16, 8), pady=(3, 5))
        ttk.Label(
            recomendacao_box,
            text=f"RECOMENDAÇÃO\n{recomendacao_curta.upper()}",
            font=("Segoe UI", 13, "bold"),
            foreground="#176B5B",
            justify="right",
            anchor="e",
        ).pack(anchor="e")

        conteudo = ttk.Panedwindow(janela, orient="horizontal")
        conteudo.pack(fill="both", expand=True, padx=14, pady=12)
        quadro_texto = ttk.Frame(conteudo, padding=5)
        quadro_grafico = ttk.Frame(conteudo, padding=5)
        conteudo.add(quadro_texto, weight=1)
        conteudo.add(quadro_grafico, weight=2)
        ttk.Label(quadro_texto, text="Relatório técnico", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 5))
        texto_frame = ttk.Frame(quadro_texto)
        texto_frame.pack(fill="both", expand=True)
        barra = ttk.Scrollbar(texto_frame, orient="vertical")
        texto = tk.Text(texto_frame, wrap="word", font=("Consolas", 9), yscrollcommand=barra.set, padx=8, pady=8)
        barra.config(command=texto.yview)
        barra.pack(side="right", fill="y")
        texto.pack(side="left", fill="both", expand=True)
        texto.insert("1.0", relatorio)
        texto.configure(state="disabled")

        ttk.Label(
            quadro_grafico,
            text="TECNOLOGIAS AVALIADAS: FIBRA ÓPTICA × MICRO-ONDAS",
            font=("Segoe UI", 10, "bold"),
            foreground="#176B5B",
        ).pack(anchor="w", pady=(0, 3))
        ttk.Label(
            quadro_grafico,
            text="Perfil do terreno e geometria do enlace de micro-ondas",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", pady=(0, 5))
        figura = Figure(figsize=(7, 5), dpi=100, constrained_layout=True)
        eixo = figura.add_subplot(111)
        x = micro["distancias_m"] / 1000.0
        visada = micro["linha_visada_m"]
        raio_60 = PERCENTUAL_FRESNEL * micro["raio_fresnel_m"]
        eixo.plot(x, altitudes, label="Elevação consultada")
        eixo.plot(x, visada, label="Linha entre antenas")
        eixo.plot(x, micro["terreno_efetivo_m"], "--", label="Terreno com curvatura efetiva")
        eixo.plot(x, visada - raio_60, ":", label="Limite inferior da zona de Fresnel (60%)")
        eixo.plot(x, visada + raio_60, ":", label="Limite superior da zona de Fresnel (60%)")
        eixo.set_xlabel("Distância ao longo do enlace (km)")
        eixo.set_ylabel("Altitude (m)")
        eixo.grid(True, alpha=0.3)
        eixo.legend(fontsize=8)
        canvas = FigureCanvasTkAgg(figura, master=quadro_grafico)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)
        rodape = ttk.Frame(janela, padding=(14, 0, 14, 10))
        rodape.pack(fill="x")
        ttk.Label(
            rodape,
            text="Resultados preliminares de simulação — não substituem levantamento de campo ou projeto executivo.",
            foreground="#666666",
        ).pack(side="left", anchor="w")
        ttk.Button(
            rodape,
            text="Exportar relatório em PDF",
            style="Primary.TButton",
            command=lambda: self._exportar_relatorio_pdf(relatorio, figura, janela),
        ).pack(side="right", padx=(10, 0))


def main():
    root = tk.Tk()
    AplicativoBackhaul(root)
    root.mainloop()


if __name__ == "__main__":
    main()
