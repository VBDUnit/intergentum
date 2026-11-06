# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_pipeline — L1 оркестрация: bytes/str → text → dom → md (doc 01 §3).

M2-минимум: плейсхолдер экстрактора (root=body, method='body_fallback'),
плейсхолдер метаданных (Metadata()), пустой каталог картинок.
Полный pipeline — S5.
"""
from __future__ import annotations

import re
from typing import Optional

from ._contract import (DomBuildError, ExtractOptions, ImageRef, Metadata, Result,
                        Stats, Warning)
from ._dom import DOMBuilder
from ._encoding import DecodedText, detect_and_decode
from ._extract import _count_words, select_content
from ._images import build_image_catalog, ImageDownloader
from ._meta import extract_metadata
from ._redirect import EMPTY_PAGE_WORDS, find_redirect
from ._render import Renderer, build_front_matter
from ._safe import clean_text
from ._util import absolutize

# ---------------------------------------------------------------- confidence (doc 04 §8)

_METHOD_BASE = {
    "semantic": 0.75,
    "scored": 0.45,
    "density_fallback": 0.30,
    "noscript_fallback": 0.25,
    "body_fallback": 0.10,
}


def _compute_confidence(method: str, words: int, outside_ratio: float = 0.0,
                        link_density: float = 0.0) -> float:
    """Формула doc 04 §8."""
    conf = _METHOD_BASE.get(method, 0.10)
    conf += 0.25 * min(1.0, words / 500)
    conf += 0.10 * (1 - min(1.0, outside_ratio))
    if link_density > 0.3:
        conf -= 0.10
    # clamp 0.02..0.99, round 2
    conf = max(0.02, min(0.99, conf))
    return round(conf, 2)


# ---------------------------------------------------------------- link rewriter (M2-минимум)

def _make_rewriter(base_url: str, absolute_links: bool):
    """LinkRewriter для M2: absolutize при absolute_links=True; иначе passthrough."""
    if not absolute_links or not base_url:
        return lambda u: u

    def rewriter(url: str) -> str:
        if not url:
            return url
        resolved = absolutize(url, base_url)
        return resolved if resolved else url

    return rewriter


def _effective_base(tree, base_url: str) -> str:
    """<base href> в <head> переопределяет адрес документа для относительных ссылок."""
    head = tree.root.find_first("head")
    base_el = head.find_first("base") if head is not None else None
    href = (base_el.attr("href") or "").strip() if base_el is not None else ""
    if not href:
        return base_url
    resolved = absolutize(href, base_url) if base_url else absolutize(href, "")
    return resolved or base_url


# ---------------------------------------------------------------- run_extract (doc 01 §3)

def run_extract(source: "str | bytes", base_url: str, opt: ExtractOptions,
                encoding_hint: Optional[str] = None) -> Result:
    """L1 Pipeline: source → markdown + metadata + images + stats + warnings.

    M2-минимум: плейсхолдер экстрактора (root=body), плейсхолдер метаданных,
    пустой каталог картинок. Не бросает на плохой контент (контракт).
    """
    all_warnings: list[Warning] = []

    # --- Шаг 0: потолок входа (F5) — до любой работы --------------------------
    size = len(source) if isinstance(source, (bytes, str)) else 0
    if opt.max_input_bytes and size > opt.max_input_bytes:
        all_warnings.append(Warning("BODY_TOO_LARGE",
                                    f"вход {size} > max_input_bytes={opt.max_input_bytes}"))
        return Result(markdown="", metadata=Metadata(), images=[],
                      stats=Stats(extraction_method="body_fallback", confidence=0.02,
                                  html_bytes=size),
                      warnings=all_warnings)

    # --- Шаг 1: ensure_text (L3 encoding) ---------------------------------
    if isinstance(source, bytes):
        decoded: DecodedText = detect_and_decode(
            source, http_charset=encoding_hint or None,
            repair_double_encoded=opt.repair_double_encoded,
            default_encodings=opt.default_encodings,
        )
        text = decoded.text
        encoding_used = decoded.encoding
        all_warnings.extend(decoded.warnings)
    else:
        # str passthrough
        text = source if isinstance(source, str) else ""
        text = text.replace("\r\n", "\n").replace("\r", "\n")   # как на bytes-пути (A4)
        encoding_used = "utf-8"

    html_bytes = len(source) if isinstance(source, bytes) else len(text.encode("utf-8", errors="replace"))

    # F5: управляющие (C0/C1), bidi и невидимые символы — вон до разбора. Заодно ни один
    # символ страницы не совпадёт с внутренними маркерами рендера (\x00–\x02).
    text = clean_text(text)

    # --- Шаг 2: DOMBuilder (L3 dom) ----------------------------------------
    try:
        tree = DOMBuilder(text, max_depth=opt.max_dom_depth, max_nodes=opt.max_dom_nodes,
                          max_attr_chars=opt.max_attr_chars).build()
    except DomBuildError as exc:
        # Пустой/не-HTML контент → Result(markdown='', warning EMPTY_CONTENT). Разобранное
        # дерево (если было) — только чтобы найти адрес переадресации: это ровно такие страницы.
        all_warnings.append(Warning("EMPTY_CONTENT", "документ пуст или не HTML"))
        partial = getattr(exc, "partial", None)
        redirect = (find_redirect(partial, _effective_base(partial, base_url), base_url, True)
                    if partial is not None else "")
        return Result(
            redirect_url=redirect,
            markdown="",
            metadata=Metadata(),
            images=[],
            stats=Stats(
                extraction_method="body_fallback",
                confidence=0.02,
                encoding_used=encoding_used,
                content_words=0,
                images_found=0,
                html_bytes=html_bytes,
            ),
            warnings=all_warnings,
        )

    all_warnings.extend(tree.warnings)

    # <base href> (HTML): относительные адреса страницы разрешаются от него. Адрес документа
    # (front matter `url:`) — тот, что дал вызывающий: страница не может его подменить.
    doc_url = base_url
    base_url = _effective_base(tree, base_url)

    # --- Шаг 3: Metadata (реальный _meta.py, S3b; ДО экстрактора — title-бонус doc 04 §5) ---
    meta, meta_warnings = extract_metadata(tree, base_url, opt.max_jsonld_chars)
    all_warnings.extend(meta_warnings)

    # --- Шаг 4: ExtractionPlan (реальный _extract.py, S3a) -------------------
    if opt.extract_main:
        plan = select_content(tree, meta, opt)
        root = plan.root
        method = plan.method
        all_warnings.extend(plan.warnings)
        conf_words, conf_outside, conf_ld = plan.words, plan.outside_ratio, plan.link_density
    else:
        # extract_main=False — весь <body> без скоринга (контракт)
        root = tree.body()
        method = "body_fallback"
        conf_words, conf_ld = None, None            # пересчитаем из body ниже
        conf_outside = 0.0                          # нет второго кандидата — весь body

    if root is None:
        # Нет body — пустой результат
        all_warnings.append(Warning("EMPTY_CONTENT", "нет <body> в документе"))
        return Result(
            redirect_url=find_redirect(tree, base_url, doc_url, True),
            markdown="",
            metadata=meta,
            images=[],
            stats=Stats(
                extraction_method="body_fallback",
                confidence=0.02,
                encoding_used=encoding_used,
                content_words=0,
                images_found=0,
                html_bytes=html_bytes,
            ),
            warnings=all_warnings,
        )

    # --- Confidence (doc 04 §8): единый источник для front matter и stats ----
    if conf_words is None:
        # extract_main=False — пересчёт из body (без скоринга)
        content_text = root.ntext()
        conf_words = _count_words(content_text)
        link_chars = sum(len(c.ntext()) for c in root.iter_elems("a"))
        conf_ld = link_chars / max(len(content_text), 1)
    confidence = _compute_confidence(method, conf_words, outside_ratio=conf_outside,
                                     link_density=conf_ld)

    # --- Шаг 5: Image catalog (реальный _images.py, S4) ---------------------
    if opt.images_mode == "drop":
        catalog: list[ImageRef] = []
    else:
        catalog = build_image_catalog(root, base_url, opt)

    # --- Шаг 6: Render ------------------------------------------------------
    rewriter = _make_rewriter(base_url, opt.absolute_links)

    if opt.images_mode == "local" and catalog:
        # B4: downloader ДО рендера; rewriter применяет local paths для ok-картинок,
        # unknown url → passthrough к absolutize (image-rewriter ПЕРВЫМ).
        downloader = ImageDownloader(
            max_bytes_per_image=opt.image_max_bytes,
            total_budget=opt.image_total_budget,
            max_workers=opt.image_workers,
            image_validator=opt.image_validator,
            base_url=base_url,
        )
        report = downloader.download_all(catalog, opt.image_dest_dir)
        local_rewriter = report.as_rewriter()
        base_rewriter = rewriter            # ВАЖНО: своё имя — иначе замыкание зовёт само себя

        def combined_rewriter(url: str) -> str:
            # image-rewriter первым; unknown → absolutize (passthrough к _make_rewriter)
            rewritten = local_rewriter(url)
            if rewritten == url:
                return base_rewriter(url)
            return rewritten

        rewriter = combined_rewriter

    renderer = Renderer(opt, base_url=base_url, link_rewriter=rewriter, title=meta.title)
    md = renderer.render(root)
    all_warnings.extend(renderer.warnings)

    # Front matter (§8) — если opt.front_matter=True
    if opt.front_matter:
        fm = build_front_matter(meta, doc_url, confidence)
        md = fm + "\n\n" + md

    # --- Шаг 7: Stats / Warnings assembly -----------------------------------
    content_words = _count_words(root.ntext())

    stats = Stats(
        extraction_method=method,
        confidence=confidence,
        encoding_used=encoding_used,
        content_words=content_words,
        images_found=len(catalog),
        html_bytes=html_bytes,
    )

    # Переадресация (0.5.0): refresh — всегда; canonical/og:url/скрипт — только если
    # основного текста нет (меньше EMPTY_PAGE_WORDS слов в выделенном содержимом)
    redirect = find_redirect(tree, base_url, doc_url, content_words < EMPTY_PAGE_WORDS)

    return Result(
        markdown=md,
        metadata=meta,
        images=catalog,
        stats=stats,
        warnings=all_warnings,
        redirect_url=redirect,
    )


__all__ = ["run_extract"]
