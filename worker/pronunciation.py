"""Normalizador fonético para TTS em PT-BR e pós-correção de siglas/termos ASR e MT."""

from __future__ import annotations

import re

# Correções determinísticas de erros comuns do Whisper em aulas de Cloud/IA.
_ASR_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bL{3,}M'?s?\b", re.IGNORECASE), lambda m: "LLMs" if m.group(0).lower().endswith("s") else "LLM"),
    (re.compile(r"\bLMLM'?s?\b", re.IGNORECASE), lambda m: "LLMs" if m.group(0).lower().endswith("s") else "LLM"),
    (re.compile(r"\bL&M'?s?\b", re.IGNORECASE), lambda m: "LLMs" if m.group(0).lower().endswith("s") else "LLM"),
    (re.compile(r"\bGenitive AI\b", re.IGNORECASE), "Generative AI"),
    (re.compile(r"\bGenrative AI\b", re.IGNORECASE), "Generative AI"),
    (re.compile(r"\bGenes of AI\b", re.IGNORECASE), "Generative AI"),
    (re.compile(r"\bGen[- ]?a[- ]?i[- ]?i\b", re.IGNORECASE), "GenAI"),
    (re.compile(r"\bGen A\.?I\.?\b", re.IGNORECASE), "GenAI"),
    (re.compile(r"\bGem and I\b", re.IGNORECASE), "Gemini"),
    (re.compile(r"\bthrough IS\b", re.IGNORECASE), "through IaaS"),
    (re.compile(r"\bIS,\s*infrastructure as a service\b", re.IGNORECASE), "IaaS, infrastructure as a service"),
    (re.compile(r"\binfrastructure as a service and pass\b", re.IGNORECASE), "infrastructure as a service and PaaS"),
    (re.compile(r"\bor I am\b", re.IGNORECASE), "or IAM"),
    (re.compile(r"\borganization load\b", re.IGNORECASE), "organization node"),
    (re.compile(r"\bfire store\b", re.IGNORECASE), "Firestore"),
    (re.compile(r"\bBig table\b", re.IGNORECASE), "Bigtable"),
    (re.compile(r"\bcold line\b", re.IGNORECASE), "Coldline"),
    (re.compile(r"\bnear line\b", re.IGNORECASE), "Nearline"),
    (re.compile(r"\bCloudrun\b", re.IGNORECASE), "Cloud Run"),
    (re.compile(r"\bpub sub\b", re.IGNORECASE), "Pub/Sub"),
    (re.compile(r"\s*\bforward slash\b\s*", re.IGNORECASE), "/"),
    (re.compile(r"\broll prompts?\b", re.IGNORECASE), lambda m: "role prompts" if m.group(0).lower().endswith("s") else "role prompt"),
    (re.compile(r"\bfew shop prompts?\b", re.IGNORECASE), lambda m: "few-shot prompts" if m.group(0).lower().endswith("s") else "few-shot prompt"),
    (re.compile(r"\bjewel st(?:ack|ock)\b", re.IGNORECASE), "dual-stack"),
    (re.compile(r"\bpater byte-byte\b", re.IGNORECASE), "petabyte"),
    (re.compile(r"\bSimple Bank\b", re.IGNORECASE), "Cymbal Bank"),
    (re.compile(r"\bsymbol bank\b", re.IGNORECASE), "Cymbal Bank"),
]

# Correções pós-tradução (PT-BR) para termos de Google Cloud que o MT traduz literalmente.
_PT_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bengenharia rápida\b", re.IGNORECASE), "engenharia de prompt"),
    (re.compile(r"\b(?:os\s+)?G[eê]meos\b", re.IGNORECASE), "Gemini"),
    (re.compile(r"\bMesa grande\b", re.IGNORECASE), "Bigtable"),
    (re.compile(r"\bfogos de artifício\b", re.IGNORECASE), "Firestore"),
    (re.compile(r"\bArmazenamento de linha próxima\b", re.IGNORECASE), "Nearline Storage"),
    (re.compile(r"\barmazenamento de linha fria\b", re.IGNORECASE), "Coldline Storage"),
    (re.compile(r"\bVPC olhando\b", re.IGNORECASE), "VPC peering"),
    (re.compile(r"\bGoogle Kubernetes Motor\b", re.IGNORECASE), "Google Kubernetes Engine"),
    (re.compile(r"\bmotores de computação\b", re.IGNORECASE), "Compute Engine"),
    (re.compile(r"\bpara a frente (?:treinamento de )?corte\b", re.IGNORECASE), "/"),
    (re.compile(r"\bsub-eventos de pub\b", re.IGNORECASE), "eventos do Pub/Sub"),
]


def clean_asr_english(text: str) -> str:
    """Corrige distorções recorrentes de siglas e termos técnicos vindos do Whisper."""
    if not text:
        return text
    result = text
    for pattern, repl in _ASR_FIXES:
        result = pattern.sub(repl, result)
    return result


def clean_pt_translation(text: str) -> str:
    """Corrige traduções literais de nomes próprios e termos técnicos do Google Cloud."""
    if not text:
        return text
    result = text
    for pattern, repl in _PT_FIXES:
        result = pattern.sub(repl, result)
    return result


# Pronúncia inglesa aproximada para a fonética do espeak-ng (pt-br) do Piper.
_ENGLISH_LETTERS_PT: dict[str, str] = {
    "A": "êi",
    "B": "bí",
    "C": "cí",
    "D": "dí",
    "E": "í",
    "F": "éf",
    "G": "djí",
    "H": "êitch",
    "I": "ái",
    "J": "djêi",
    "K": "kêi",
    "L": "él",
    "M": "êm",
    "N": "ên",
    "O": "ôu",
    "P": "pí",
    "Q": "quiú",
    "R": "ár",
    "S": "és",
    "T": "tí",
    "U": "iú",
    "V": "ví",
    "W": "dâbliu",
    "X": "écs",
    "Y": "uái",
    "Z": "zí",
}

_SPECIAL_ACRONYMS: dict[str, str] = {
    "IA": "í á",
    "AI": "êi ái",
    "GenAI": "djen êi ái",
    "LLM": "él él êm",
    "LLMs": "él él émes",
    "LMM": "él êm êm",
    "LMMs": "él êm émes",
    "VLM": "ví él êm",
    "VLMs": "ví él émes",
    "ML": "êm él",
    "DL": "dí él",
    "NLP": "ên él pí",
    "RL": "ár él",
    "RLHF": "ár él êitch éf",
    "RAG": "rág",
    "API": "êi pí ái",
    "APIs": "êi pí áis",
    "REST": "rést",
    "gRPC": "djí ár pí cí",
    "SDK": "és dí kêi",
    "SDKs": "és dí kêis",
    "CLI": "cí él ái",
    "GUI": "gui",
    "UI": "iú ái",
    "UX": "iú écs",
    "CPU": "cí pí iú",
    "CPUs": "cí pí iús",
    "GPU": "djí pí iú",
    "GPUs": "djí pí iús",
    "TPU": "tí pí iú",
    "TPUs": "tí pí iús",
    "RAM": "rãm",
    "SQL": "és quiú él",
    "NoSQL": "nôu és quiú él",
    "JSON": "djêi zon",
    "YAML": "iámol",
    "XML": "écs êm él",
    "HTML": "êitch tí êm él",
    "CSS": "cí és és",
    "URL": "iú ár él",
    "URLs": "iú ár éls",
    "URI": "iú ár ái",
    "HTTP": "êitch tí tí pí",
    "HTTPS": "êitch tí tí pí és",
    "SSH": "és és êitch",
    "SSL": "és és él",
    "TLS": "tí él és",
    "DNS": "dí ên és",
    "VPN": "ví pí ên",
    "VPC": "ví pí cí",
    "IAM": "ái êi êm",
    "GCP": "djí cí pí",
    "GKE": "djí kêi í",
    "GCE": "djí cí í",
    "GCS": "djí cí és",
    "VM": "ví êm",
    "VMs": "ví émes",
    "ID": "ái dí",
    "IDs": "ái dís",
    "OS": "ôu és",
    "IO": "ái ôu",
    "I/O": "ái ôu",
    "CI/CD": "cí ái cí dí",
    "Pub/Sub": "pâb sâb",
    "DevOps": "dév óps",
    "MLOps": "êm él óps",
    "AIOps": "êi ái óps",
    "SaaS": "sás",
    "PaaS": "pás",
    "IaaS": "ái ás",
    "K8s": "kubernétis",
    "PDF": "pí dí éf",
    "CSV": "cí és ví",
    "TTL": "tí tí él",
    "SLA": "és él êi",
    "SLO": "és él ôu",
    "SLI": "és él ái",
    "ROI": "ár ôu ái",
    "IPv4": "ái pí ví quatro",
    "IPv6": "ái pí ví seis",
    "QA": "quiú êi",
    "OK": "ôu kêi",
}

# Frases compostas primeiro, depois termos isolados para não conflitar na substituição.
_ENGLISH_WORDS_PT: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bCompute Engine\b", re.IGNORECASE), "compiút êndjin"),
    (re.compile(r"\bCloud Run\b", re.IGNORECASE), "cláud rân"),
    (re.compile(r"\bCloud Shell\b", re.IGNORECASE), "cláud chél"),
    (re.compile(r"\bCloud Storage\b", re.IGNORECASE), "cláud istóredj"),
    (re.compile(r"\bCloud SQL\b", re.IGNORECASE), "cláud és quiú él"),
    (re.compile(r"\bGoogle Cloud\b", re.IGNORECASE), "gúgol cláud"),
    (re.compile(r"\bGemini\b", re.IGNORECASE), "djêminai"),
    (re.compile(r"\bVertex\b", re.IGNORECASE), "vértecs"),
    (re.compile(r"\bBigQuery\b", re.IGNORECASE), "big quéry"),
    (re.compile(r"\bBigtable\b", re.IGNORECASE), "big têibol"),
    (re.compile(r"\bFirestore\b", re.IGNORECASE), "fáierstór"),
    (re.compile(r"\bSpanner\b", re.IGNORECASE), "ispêner"),
    (re.compile(r"\bNearline\b", re.IGNORECASE), "niârláine"),
    (re.compile(r"\bColdline\b", re.IGNORECASE), "côudláine"),
    (re.compile(r"\bStandard Storage\b", re.IGNORECASE), "istândard istóredj"),
    (re.compile(r"\bArchive Storage\b", re.IGNORECASE), "arcáiv istóredj"),
    (re.compile(r"\bCloud\b", re.IGNORECASE), "cláud"),
    (re.compile(r"\bgcloud\b", re.IGNORECASE), "djí cláud"),
    (re.compile(r"\bEngine\b", re.IGNORECASE), "êndjin"),
    (re.compile(r"\bpeering\b", re.IGNORECASE), "pírin"),
    (re.compile(r"\bKubernetes\b", re.IGNORECASE), "kubernétis"),
    (re.compile(r"\bTerraform\b", re.IGNORECASE), "térraform"),
    (re.compile(r"\bDocker\b", re.IGNORECASE), "dóquer"),
    (re.compile(r"\bCymbal\b", re.IGNORECASE), "címbal"),
    (re.compile(r"\bhub-and-spoke\b", re.IGNORECASE), "râb end ispôuk"),
    (re.compile(r"\bzero-shot\b", re.IGNORECASE), "zírou chót"),
    (re.compile(r"\bone-shot\b", re.IGNORECASE), "uân chót"),
    (re.compile(r"\bfew-shot\b", re.IGNORECASE), "fiú chót"),
    (re.compile(r"\bPipeline\b", re.IGNORECASE), "páipiláine"),
    (re.compile(r"\bPipelines\b", re.IGNORECASE), "páipiláines"),
    (re.compile(r"\bPrompt\b", re.IGNORECASE), "prómpt"),
    (re.compile(r"\bPrompts\b", re.IGNORECASE), "prómpts"),
    (re.compile(r"\bToken\b", re.IGNORECASE), "tôuken"),
    (re.compile(r"\bTokens\b", re.IGNORECASE), "tôukens"),
    (re.compile(r"\bEmbedding\b", re.IGNORECASE), "embédin"),
    (re.compile(r"\bEmbeddings\b", re.IGNORECASE), "embédins"),
    (re.compile(r"\bFine[- ]tuning\b", re.IGNORECASE), "fáin túnin"),
    (re.compile(r"\bServerless\b", re.IGNORECASE), "sérverles"),
    (re.compile(r"\bFramework\b", re.IGNORECASE), "frêimuork"),
    (re.compile(r"\bFrameworks\b", re.IGNORECASE), "frêimuorks"),
    (re.compile(r"\bDeploy\b", re.IGNORECASE), "diplói"),
    (re.compile(r"\bWorkflow\b", re.IGNORECASE), "uôrkflôu"),
    (re.compile(r"\bDashboard\b", re.IGNORECASE), "déchbórd"),
]

_GENERIC_ACRONYM_RE = re.compile(r"\b([A-Z]{2,6})(s?)\b")

_PT_KEEP_UPPER = {
    "DE", "DA", "DO", "DAS", "DOS", "EM", "NO", "NA", "NOS", "NAS",
    "UM", "UMA", "OU", "SE", "AO", "AOS", "AS", "OS", "POR", "COM",
    "QUE", "PARA", "COMO", "MAS", "SEM", "SOB", "SIM", "NÃO", "NAO",
    "EU", "TU", "ELE", "ELA", "NOS", "VOS", "SÃO", "SAO", "SER", "TER",
    "ESTE", "ESTA", "ISSO", "ISTO", "AQUI", "MAIS", "MUITO", "BEM",
}


def _spell_english_acronym(letters: str, plural: str) -> str:
    parts = [_ENGLISH_LETTERS_PT.get(ch, ch) for ch in letters]
    if plural == "s" and parts:
        last_ch = letters[-1]
        if last_ch in ("M", "N"):
            parts[-1] = "émes" if last_ch == "M" else "ênis"
        elif last_ch in ("F", "L", "R", "S", "X"):
            parts[-1] = parts[-1] + "es" if last_ch in ("S", "X") else parts[-1] + "s"
        else:
            parts[-1] = parts[-1] + "s"
    return " ".join(parts)


def normalize_for_tts(text: str) -> str:
    """Converte siglas e termos em inglês para grafia fonética amigável ao Piper PT-BR."""
    if not text:
        return text

    result = text

    for term, phonetic in sorted(_SPECIAL_ACRONYMS.items(), key=lambda kv: len(kv[0]), reverse=True):
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])")
        result = pattern.sub(phonetic, result)

    def _replace_generic(match: re.Match[str]) -> str:
        letters = match.group(1)
        plural = match.group(2)
        if not plural and letters in _PT_KEEP_UPPER:
            return match.group(0)
        return _spell_english_acronym(letters, plural)

    result = _GENERIC_ACRONYM_RE.sub(_replace_generic, result)

    for pattern, phonetic in _ENGLISH_WORDS_PT:
        result = pattern.sub(phonetic, result)

    return result
