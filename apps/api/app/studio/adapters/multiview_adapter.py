"""Adapter wrapping AdCraft's product_upload_multiview_compiler for Studio Product Multiview previews.

Invariant:
- The compiled grid/contact sheet is for human preview only.
- Model inputs ALWAYS come from independent StudioPanel records in ReferenceBundle.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services.product_upload_multiview_compiler import (
    MAX_PRODUCT_MULTIVIEW_IMAGES,
    MIN_PRODUCT_MULTIVIEW_IMAGES,
    compile_product_multiview_images,
)


def compile_preview_sheet(image_paths: list[Path], output_path: Path) -> dict[str, Any]:
    """Compile 2..N independent Studio panel files into a bounded preview sheet using AdCraft's FFmpeg compiler."""
    if not (MIN_PRODUCT_MULTIVIEW_IMAGES <= len(image_paths) <= MAX_PRODUCT_MULTIVIEW_IMAGES):
        raise ValueError(
            f"Product multiview preview requires between {MIN_PRODUCT_MULTIVIEW_IMAGES} "
            f"and {MAX_PRODUCT_MULTIVIEW_IMAGES} images, got {len(image_paths)}."
        )
    compiled = compile_product_multiview_images(image_paths=image_paths, output_path=output_path)
    return {
        "preview_only": True,
        "output_path": str(compiled.output_path),
        "width": compiled.width,
        "height": compiled.height,
        "source_count": len(image_paths),
    }
