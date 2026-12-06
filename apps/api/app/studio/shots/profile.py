"""Fixed 15-second 9:16 shot profile and the twelve compiler blocking checks (design: shot package & Prompt Compiler)."""

from __future__ import annotations

ASPECT = "9:16"
SHOT_PROFILE: dict[str, float] = {"SH-002": 2.5, "SH-003": 2.0, "SH-004": 3.5, "SH-005": 2.5, "SH-006": 2.5, "SH-008": 2.0}
TOTAL_SECONDS = 15.0
SUBTITLE_LANG = "en-US"
UI_LANG = "zh-CN"
COMPILER_VERSION = "shot-compiler/1.0.0"

CHECKS: tuple[str, ...] = (
    "REFERENCE_MISSING",        # 1  every declared reference is resolved into a bundle
    "REFERENCE_NOT_LOCKED",     # 2  each pinned asset version is still LOCKED
    "RIGHTS_NOT_CLEARED",       # 3  each pinned asset version has CLEARED rights
    "REFERENCE_HASH_MISMATCH",  # 4  pinned version/panel hashes equal the stored ones
    "CLAIM_NOT_APPROVED",       # 5  every claim used is in a human-approved ClaimRegister
    "FACT_UNKNOWN",             # 6  no used claim rests on an UNKNOWN/CONFLICT fact
    "LABEL_NOT_L0",             # 7  visible labels come only from the L0 label panel
    "PRODUCT_STATE_UNKNOWN",    # 8  product states exist in the SKU state dictionary
    "ACTION_NOT_ALLOWED",       # 9  the action transition exists in the SKU state dictionary
    "DURATION_INVALID",         # 10 shot duration equals the profile duration
    "ASPECT_INVALID",           # 11 aspect is 9:16
    "TEXT_AUDIO_POLICY",        # 12 en-US subtitle, zh-CN UI text, no dialogue / voice-over
)
