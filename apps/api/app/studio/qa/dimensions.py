"""Continuity dimensions, severities, defect codes and the repair playbook (design §13)."""

from __future__ import annotations

DIMENSIONS = (
    "CHARACTER_IDENTITY", "WARDROBE", "MAKEUP", "PRODUCT_PACKAGING", "PRODUCT_LABEL", "PRODUCT_CONTENT", "PRODUCT_STATE",
    "SCENE_LAYOUT", "LIGHTING", "PROP_POSITION", "ACTION_STATE", "SCREEN_DIRECTION", "TIMELINE", "CLAIM_CONSISTENCY",
)
SEVERITIES = ("BLOCK", "HARD_FAIL", "WARN", "INFO")
SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES)}  # lower = worse
QA_SCORES = ("product_fidelity", "character_consistency", "anatomy", "motion_naturalness", "scene_consistency", "composition", "narrative_clarity")

# the five deterministic checks from design §13.2, each tied to the dimension it evidences
DETERMINISTIC = {
    "LABEL_OCR": {"dimension": "PRODUCT_LABEL", "severity": "HARD_FAIL", "repair": "COMPOSITE_L0"},
    "PACKAGING_GEOMETRY": {"dimension": "PRODUCT_PACKAGING", "severity": "HARD_FAIL", "repair": "REGENERATE"},
    "FACE_EMBEDDING": {"dimension": "CHARACTER_IDENTITY", "severity": "HARD_FAIL", "repair": "REGENERATE"},
    "CLOTHING_COLOR": {"dimension": "WARDROBE", "severity": "WARN", "repair": "REGENERATE"},
    "SCENE_ANCHOR": {"dimension": "SCENE_LAYOUT", "severity": "WARN", "repair": "REGENERATE"},
}
# hard checks that apply to every clip (design §13.5 hard failures: duration/aspect, garbled text, provenance)
HARD_CHECKS = {
    "CONTAINER_PROFILE": {"dimension": "TIMELINE", "severity": "HARD_FAIL", "repair": "REGENERATE"},
    "FRAME_INTEGRITY": {"dimension": "ACTION_STATE", "severity": "HARD_FAIL", "repair": "REGENERATE"},
    "AUDIO_POLICY": {"dimension": "CLAIM_CONSISTENCY", "severity": "HARD_FAIL", "repair": "REGENERATE"},
    "PROVENANCE": {"dimension": "CLAIM_CONSISTENCY", "severity": "BLOCK", "repair": None},
}
ALL_CHECKS = {**DETERMINISTIC, **HARD_CHECKS}
# findings that a person may never waive
UNWAIVABLE = frozenset({"PROVENANCE", "CONTAINER_PROFILE", "LABEL_OCR", "AUDIO_POLICY"})

# which check is required for a shot, derived from the shot package (never from the generated video)
def required_checks(package: dict, refs: list[dict]) -> list[str]:
    need = ["CONTAINER_PROFILE", "FRAME_INTEGRITY", "AUDIO_POLICY", "PROVENANCE"]
    if (package.get("label") or {}).get("visible"):
        need += ["LABEL_OCR", "PACKAGING_GEOMETRY"]
    roles = {r.get("role") for r in refs}
    if "persona" in roles:
        need += ["FACE_EMBEDDING", "CLOTHING_COLOR"]
    if "background" in roles:
        need.append("SCENE_ANCHOR")
    return need
