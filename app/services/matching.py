"""Сопоставление одинаковых товаров из разных магазинов."""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.config import get_settings
from app.services.normalization import (
    COLOR_TOKENS,
    MODEL_DISTINGUISHERS,
    _STORAGE_RE,
    normalize_article,
    normalize_brand,
    normalize_text,
    name_tokens,
)


@dataclass
class ProductIdentity:
    name: str
    brand: str | None = None
    model: str | None = None
    article: str | None = None
    specifications: dict | None = None
    category: str | None = None


@dataclass
class MatchResult:
    confidence: float
    decision: str
    reasons: list[str] = field(default_factory=list)
    blocked: bool = False
    method: str | None = None


def _model_tokens(model: str | None, brand: str | None) -> list[str]:
    tokens = normalize_text(model).split()
    brand_tokens = set(normalize_text(brand).split())
    return [token for token in tokens if token and token not in brand_tokens]


def _is_storage(token: str) -> bool:
    return bool(_STORAGE_RE.match(token))


def _is_soft_variant(token: str) -> bool:
    return _is_storage(token) or token in COLOR_TOKENS


def model_relation(left: ProductIdentity, right: ProductIdentity) -> str:
    """same | variant | conflict | unknown."""
    left_brand, right_brand = normalize_brand(left.brand), normalize_brand(right.brand)
    if left_brand and right_brand and left_brand != right_brand:
        return "unknown"
    left_tokens = _model_tokens(left.model, left.brand)
    right_tokens = _model_tokens(right.model, right.brand)
    if not left_tokens or not right_tokens:
        return "unknown"
    if left_tokens == right_tokens:
        return "same"
    difference = set(left_tokens).symmetric_difference(right_tokens)
    if any(token in MODEL_DISTINGUISHERS for token in difference):
        return "conflict"
    if difference and all(_is_soft_variant(token) for token in difference):
        return "variant"
    return "conflict"


def _name_similarity(left: ProductIdentity, right: ProductIdentity) -> float:
    left_tokens = set(name_tokens(left.name, left.brand))
    right_tokens = set(name_tokens(right.name, right.brand))
    if not left_tokens or not right_tokens:
        return 0.0
    jaccard = len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
    sequence = SequenceMatcher(
        None,
        " ".join(sorted(left_tokens)),
        " ".join(sorted(right_tokens)),
    ).ratio()
    return 0.65 * jaccard + 0.35 * sequence


def _spec_similarity(left: ProductIdentity, right: ProductIdentity) -> float:
    left_specs = left.specifications or {}
    right_specs = right.specifications or {}
    if not left_specs or not right_specs:
        return 0.0
    left_map = {normalize_text(str(key)): normalize_text(str(value)) for key, value in left_specs.items()}
    right_map = {normalize_text(str(key)): normalize_text(str(value)) for key, value in right_specs.items()}
    shared = set(left_map) & set(right_map)
    if not shared:
        return 0.0
    matches = sum(1 for key in shared if left_map[key] == right_map[key] and left_map[key])
    return matches / len(shared)


def score_products(left: ProductIdentity, right: ProductIdentity) -> MatchResult:
    settings = get_settings()
    reasons: list[str] = []
    left_article = normalize_article(left.article)
    right_article = normalize_article(right.article)
    left_brand, right_brand = normalize_brand(left.brand), normalize_brand(right.brand)
    brands_present = bool(left_brand and right_brand)
    same_brand = brands_present and left_brand == right_brand
    relation = model_relation(left, right)

    same_article = bool(left_article and left_article == right_article)
    if brands_present and not same_brand:
        return MatchResult(0.0, "none", ["разные бренды"], blocked=True)
    if relation == "conflict":
        return MatchResult(0.0, "none", ["разные модели или модификации"], blocked=True)

    if left.category and right.category and normalize_text(left.category) != normalize_text(right.category):
        if same_article or same_brand and relation == "same":
            return MatchResult(0.74, "review", ["разные категории устройств"])

    def capacities(item: ProductIdentity) -> set[int]:
        text = f"{item.name} {item.model or ''}".lower()
        return {
            int(number) * (1024 if unit in {"tb", "тб"} else 1)
            for number, unit in re.findall(r"(\d+)\s*(gb|гб|tb|тб)\b", text)
        }

    left_capacity, right_capacity = capacities(left), capacities(right)
    if left_capacity and right_capacity and left_capacity != right_capacity:
        return MatchResult(0.0, "none", ["разный объём памяти"], blocked=True)

    def specs(item: ProductIdentity) -> dict[str, str]:
        return {
            normalize_text(str(key)): str(value).strip().lower().replace(",", ".")
            for key, value in (item.specifications or {}).items()
            if value is not None and str(value).strip()
        }

    left_specs, right_specs = specs(left), specs(right)
    critical = {
        "память",
        "оперативная память",
        "накопитель",
        "объем",
        "диагональ",
        "экран",
        "тип",
        "процессор",
        "видеокарта",
        "поколение",
        "модификация",
    }
    for key in sorted(critical & left_specs.keys() & right_specs.keys()):
        if left_specs[key] != right_specs[key]:
            return MatchResult(0.0, "none", [f"{key}: {left_specs[key]} / {right_specs[key]}"], blocked=True)

    def colors(item: ProductIdentity) -> set[str]:
        return set(normalize_text(f"{item.name} {item.model or ''}").split()) & COLOR_TOKENS

    left_colors, right_colors = colors(left), colors(right)
    different_color = (left_colors and right_colors and left_colors.isdisjoint(right_colors)) or (
        "цвет" in left_specs and "цвет" in right_specs and left_specs["цвет"] != right_specs["цвет"]
    )
    if different_color and (same_article or (same_brand and relation in {"same", "variant"})):
        return MatchResult(0.74, "review", ["различается цвет"])

    if same_article:
        return MatchResult(0.97, _decision(0.97, False), ["совпал артикул"])

    name_score = _name_similarity(left, right)
    spec_score = _spec_similarity(left, right)

    if same_brand and relation == "same":
        reasons.append("совпали бренд и модель")
        if name_score >= 0.35:
            reasons.append("названия похожи")
        if spec_score >= 0.5:
            reasons.append("характеристики совпали")
        return MatchResult(0.93, _decision(0.93, False), reasons, blocked=False)

    score = 0.0
    if same_brand and relation == "variant":
        score = 0.74
        reasons.append("одна линейка, отличается память или цвет")
    elif same_brand and relation == "unknown":
        score = 0.25 + 0.45 * name_score + 0.2 * spec_score
        reasons.append("бренд совпал, модель указана не у обоих")
    elif brands_present and not same_brand:
        score = min(0.45, 0.35 * name_score)
        reasons.append("разные бренды")
    else:
        score = 0.55 * name_score + 0.35 * spec_score
        if name_score >= 0.8:
            reasons.append("похожие названия")
        if spec_score >= 0.5:
            reasons.append("характеристики частично совпали")

    if name_score >= 0.75 and "похожие названия" not in reasons and same_brand:
        reasons.append("похожие названия")

    # Без артикула и точной пары бренд+модель автоматически не сливаем.
    if score >= settings.auto_match_threshold and not (same_brand and relation == "same"):
        score = min(score, settings.auto_match_threshold - 0.01)

    decision = _decision(score, blocked=False)
    if decision == "none":
        reasons = reasons or ["недостаточно совпадений"]
    return MatchResult(round(score, 4), decision, reasons, blocked=False)


def _decision(score: float, blocked: bool) -> str:
    if blocked or score <= 0:
        return "none"
    settings = get_settings()
    if score >= settings.auto_match_threshold:
        return "match"
    if score >= settings.review_threshold:
        return "review"
    return "none"
