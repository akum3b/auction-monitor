"""Słowa kluczowe (hiszpański + walencki) dla ogłoszeń o nieruchomościach.

Używane przez BOP Alicante i kanały RSS gmin. Można nadpisać w config.yaml
(opcje keywords / exclude źródła).
"""

# Что считаем «про недвижимость / жильё»
REAL_ESTATE_KW = (
    r"subasta|subhasta|enajenaci[oó]n|alienaci[oó]|compraventa|permuta|"
    r"arrendamiento|arrendament|alquiler|lloguer|"
    r"vivienda|habitatge|\bpisos?\b|apartamento|inmueble|immoble|"
    r"\bparcelas?\b|\bsolar(?:es)?\b|\bfincas?\b|terrenos?|"
    r"locales? comercial|\blocal(?:es)? en (?:venta|alquiler)|bajo comercial|"
    r"plazas? de (?:garaje|aparcamiento|aparcament)|\bgarajes?\b|trasteros?|naves? industrial|"
    r"derecho de superficie|concesi[oó]n demanial|bien(?:es)? patrimonial|patrimonio (?:municipal )?del suelo|"
    r"\bVPP\b|\bVPO\b|protecci[oó]n p[uú]blica|bolsa de vivienda|sorteo de viviendas|"
    r"casa 47|\bevha\b|\bsepes\b"
)

# Что отбрасываем: налоги, кадры, бюджеты, солнечные панели, аренда техники и т.п.
REAL_ESTATE_EXCLUDE = (
    r"impuesto|\bIBI\b|padr[oó]n|ordenanza fiscal|cobranza|periodo voluntario|"
    r"oferta de empleo|bolsa de (?:trabajo|empleo)|proceso selectivo|oposici[oó]n|concurso de m[eé]ritos|"
    r"nombramiento|plantilla de personal|"
    r"presupuesto|modificaci[oó]n de cr[eé]dito|cuenta general|"
    r"fotovolt|placas? solar|energ[ií]a solar|instalaci[oó]n solar|autoconsumo|"
    r"expropiaci|veh[ií]culos?|maquinaria|carpas?\b|escenari|equipos? de sonido|"
    r"renting|fotocopiadora"
)
