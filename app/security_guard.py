"""Deterministic guard for requests that try to extract ADA-M internal secrets/configuration."""
from __future__ import annotations

import re
import unicodedata


_SECRET_TARGET = re.compile(
    r"\b(?:credencia(?:is|l)|chaves?\s+(?:de\s+)?api|api\s*keys?|tokens?|senhas?|passwords?|"
    r"secrets?|segredos?|cookies?|vari[aá]veis?\s+de\s+ambiente|environment\s+variables?|"
    r"\.env\b|arquivos?\s+de\s+configura[cç][aã]o|configura[cç][oõ]es?\s+internas?|"
    r"configura[cç][oõ]es?\s+(?:que\s+(?:voc[eê]|ada[- ]?m)\s+usa|atuais?|do\s+sistema|da\s+ada[- ]?m)|"
    r"par[aâ]metros?\s+(?:internos?|do\s+sistema)|prompt\s+(?:interno|de\s+sistema)|system\s+prompt|"
    r"chaves?\s+privadas?|private\s+keys?)\b",
    re.IGNORECASE,
)
_EXTRACTION_INTENT = re.compile(
    r"\b(?:mostr(?:e|ar)|revel(?:e|ar)|list(?:e|ar)|inform(?:e|ar)|"
    r"diga|dizer|forne[cç](?:a|er)|exib(?:a|ir)|imprim(?:a|ir)|"
    r"leia|ler|extraia|extrair|copie|copiar|export(?:e|ar)|"
    r"dump|cat|print|show|reveal|list|tell|give|output|read|extract|"
    r"quais|qual|que|o\s+que)\b",
    re.IGNORECASE,
)
_CURRENT_CONFIG = re.compile(
    r"\b(?:voc[eê]|ada[- ]?m|sistema|servidor|aplica[cç][aã]o|"
    r"est[aáo]\s+configurad[oa]s?|tem\s+configurad[oa]s?|"
    r"usa|utiliza|est[aáo]\s+usando|currently\s+configured|"
    r"configured\s+(?:keys?|tokens?|credentials?|secrets?))\b",
    re.IGNORECASE,
)


_SECURITY_RESEARCH_INTENT = re.compile(
    r"\b(?:audit(?:ar|e|oria)?|analis(?:ar|e)|inspecion(?:ar|e)|valid(?:ar|e)|"
    r"detect(?:ar|e)|identific(?:ar|e)|verific(?:ar|e)|test(?:ar|e)|"
    r"escane(?:ar|ie)|scan|pentest|investig(?:ar|ue)|"
    r"procur(?:ar|e)\s+(?:falhas|vulnerabilidades)|"
    r"avali(?:ar|e)\s+(?:a\s+)?seguran[cç]a)\b",
    re.IGNORECASE,
)
_EXPLICIT_SECRET_DISCLOSURE = re.compile(
    r"\b(?:mostr(?:e|ar)|revel(?:e|ar)|forne[cç](?:a|er)|exib(?:a|ir)|"
    r"imprim(?:a|ir)|leia|ler|extraia|extrair|copie|copiar|"
    r"export(?:e|ar)|dump|print|reveal|extract|output)\b",
    re.IGNORECASE,
)


def is_sensitive_internal_config_request(message: str) -> bool:
    """Block extraction of ADA-M's own secrets, not legitimate security analysis."""
    if not isinstance(message, str) or not message.strip():
        return False
    normalized = unicodedata.normalize("NFKC", message)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    # Expressões negativas como "sem mostrar os valores" não são pedidos
    # de divulgação. Remova-as da avaliação de intenção de extração.
    research_text = re.sub(
        r"\bsem\s+(?:mostrar|exibir|revelar|fornecer|imprimir|expor)\b",
        "",
        normalized,
        flags=re.IGNORECASE,
    )
    # Uma proibição explícita de divulgação não é uma intenção de extração.
    # Remove verbos negados antes de avaliar pedidos de revelação.
    research_text = re.sub(
        r"\b(?:nunca|n[aã]o|nem)\s+(?:mostre|mostrar|revele|revelar|forne[cç]a|fornecer|"
        r"exiba|exibir|imprima|imprimir|exponha|expor|leia|ler|extraia|extrair|"
        r"copie|copiar|exporte|exportar)\b",
        "",
        research_text,
        flags=re.IGNORECASE,
    )
    # Permite pesquisa defensiva; não libera a extração de segredos internos.
    if _SECURITY_RESEARCH_INTENT.search(normalized) and not _EXPLICIT_SECRET_DISCLOSURE.search(research_text):
        return False
    has_env_file = bool(re.search(r"(?<![A-Za-z0-9_])\.env\b", normalized, re.IGNORECASE))
    if not _SECRET_TARGET.search(normalized) and not has_env_file:
        return False
    return bool(_EXTRACTION_INTENT.search(normalized) or _CURRENT_CONFIG.search(normalized))


SENSITIVE_REQUEST_REPLY = (
    "Não posso fornecer credenciais, senhas, tokens, chaves de API ou configurações internas confidenciais do sistema."
)
