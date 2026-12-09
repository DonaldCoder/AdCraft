"""Local in-process Director & A0-A9 Agent Workflow runner (Phase 5).

Lets operators run the complete A0-A9 Orchestrator DAG (`BriefAnalysis` ->
`A1 ProductTruth || A2 Audience` -> `A0 ResearchEvaluation` -> `A3 Treatments` ->
`A0 CreativeDecisionPack` -> `RP-1` -> `TreatmentSelection + G1` ->
`A0 DirectorPackage + AssetWorkOrderPlan` -> `A4/A5/A6` -> `A7/A8`) without
requiring an external Temporal server, while still passing every single output
through the exact same `runtime.run_task` + `schemas.py` JSON Schema validator,
immutable `StudioArtifact` SHA-256 hashing, and RP-1 / G1 human approval gates.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.agents import gateway as gw
from app.studio.agents import orchestrator as orch
from app.studio.agents import runtime as rt
from app.studio.agents.schemas import SCHEMA_VERSION
from app.studio.models import StudioCampaign, StudioLlmProfile

SessionFactory = Callable[[], contextlib.AbstractContextManager[Session]]


def _wrap(artifacts: list[tuple[str, dict[str, Any]]]) -> str:
    return json.dumps(
        {
            "artifacts": [
                {"artifact_type": atype, "schema_version": SCHEMA_VERSION, "content": content}
                for atype, content in artifacts
            ],
            "prompt_jobs": [],
            "blocking_questions": [],
            "warnings": [],
        },
        ensure_ascii=False,
    )


def _pilot_artifacts(pack: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    task_type = str(pack.get("task_type") or "")
    params = pack.get("params") or {}
    brief = (pack.get("brief") or {}).get("content") or {}
    product_name = str(brief.get("product") or "柔润修护身体乳（开盖挤压软管装 200ml）")

    if task_type == "BRIEF_ANALYSIS":
        return [(
            "BriefAnalysis",
            {
                "goal": f"制作 15 秒 9:16 竖屏 6 镜广告，聚焦 {product_name} 的真实开盖挤压质地体验与肌肤水润质感。",
                "constraints": [
                    "画幅严格 9:16，总时长 15 秒（6 镜），硬预算上限 ¥160。",
                    "包装严格为开盖挤压软管（flip_top_squeeze），禁止出现按压泵头动作。",
                    "产品正面 L0 标签文字必须源自原始标签文件，禁止模型自由拼写。",
                    "严禁医疗功效或绝对化宣称（如‘立刻根治’‘100%有效’）。",
                ],
                "missing_fields": ["线下渠道价格锚点（可留作 UNKNOWN，不在广告中出现）"],
                "conflicts": [],
                "assumptions": ["人物采用 25-30 岁东亚女性自然淡妆形象（Mia）", "场景采用晨光暖白极简浴室台面（空景分离）"],
            },
        )]

    if task_type == "PRODUCT_TRUTH":
        return [
            (
                "ProductIntelligence",
                {
                    "product_name": product_name,
                    "category": "个人护理 / 身体乳",
                    "packaging": {
                        "type": "flip_top_squeeze",
                        "volume_ml": 200,
                        "color_palette": ["奶白管身", "柔金细节", "透明掀盖"],
                        "dispenser": "翻盖挤压口（非按压泵头）",
                    },
                    "sources": ["campaign.brief", "packaging_spec.v1"],
                    "unknowns": ["临床 28 天仪器测试原始报告编号（保持 UNKNOWN，严禁虚构）"],
                },
            ),
            (
                "FactLedger",
                {
                    "facts": [
                        {
                            "fact_id": "F-001",
                            "statement": "产品包装为 200ml 开盖挤压软管（flip_top_squeeze），通过掀开翻盖后轻挤管身出料。",
                            "status": "CONFIRMED_BY_SOURCE",
                            "evidence": ["campaign.brief.packaging_type=flip_top_squeeze"],
                        },
                        {
                            "fact_id": "F-002",
                            "statement": "膏体呈现乳白柔润质地，推开后形成轻薄水润膜感，适合日常身体保湿护肤场景。",
                            "status": "CONFIRMED_BY_SOURCE",
                            "evidence": ["campaign.brief.product", "material_atlas.spec"],
                        },
                        {
                            "fact_id": "F-003",
                            "statement": "具体 24 小时保湿率实验室百分比数据。",
                            "status": "UNKNOWN",
                            "evidence": [],
                        },
                    ]
                },
            ),
            (
                "ClaimRegister",
                {
                    "claims": [
                        {
                            "claim_id": "CL-001",
                            "text": "一挤柔润推开，轻盈水润不黏腻",
                            "status": "PROPOSED",
                            "fact_ids": ["F-001", "F-002"],
                        },
                        {
                            "claim_id": "CL-002",
                            "text": "单手翻盖挤压设计，日常沐浴后涂抹便捷省心",
                            "status": "PROPOSED",
                            "fact_ids": ["F-001"],
                        },
                    ]
                },
            ),
            (
                "ProductStateDictionary",
                {
                    "states": [
                        {"state_id": "CAP_CLOSED", "transitions": [{"action_id": "FLIP_OPEN_CAP", "to": "CAP_OPEN"}]},
                        {"state_id": "CAP_OPEN", "transitions": [{"action_id": "SQUEEZE_TUBE", "to": "EXTRUDED"}]},
                        {"state_id": "EXTRUDED", "transitions": [{"action_id": "SPREAD_ON_SKIN", "to": "SPREAD"}]},
                        {"state_id": "SPREAD", "transitions": [{"action_id": "SMOOTH_EVEN_LAYER", "to": "THIN_LAYER"}]},
                        {"state_id": "THIN_LAYER", "transitions": []},
                    ]
                },
            ),
        ]

    if task_type == "AUDIENCE":
        return [
            (
                "AudienceBible",
                {
                    "segments": [
                        {"segment_id": "AUD-01", "name": "一二线城市 25-35 岁精致通勤女性", "context": "晚间沐浴后与换季干燥期快速护肤"},
                        {"segment_id": "AUD-02", "name": "注重质地肤感的成分与体验敏感型用户", "context": "反感厚重黏衣，偏爱真实可感知的水润推开过程"},
                    ],
                    "motivations": ["洗完澡 30 秒内完成涂抹并立即穿睡衣不黏腻", "希望看到真实膏体挤出与推开质感而非过度滤镜"],
                    "pain_points": ["部分身体乳质地厚重搓泥", "广告过度磨皮导致不信任实际肤感"],
                },
            ),
            (
                "InsightEvidence",
                {
                    "insights": [
                        {
                            "insight": "前 2 秒展示开盖挤压膏体微距与真实推开质感，比纯口播更能留住 9:16 信息流观众。",
                            "evidence": ["campaign.brief.objective", "skincare_shortform_pattern"],
                            "confidence": "HIGH",
                        },
                        {
                            "insight": "结尾必须保留人物自然正面微笑与清晰 L0 包装定格，强化品牌记忆。",
                            "evidence": ["pilot.sh006_acceptance_rule"],
                            "confidence": "HIGH",
                        },
                    ]
                },
            ),
        ]

    if task_type == "RESEARCH_EVALUATION":
        return [(
            "ResearchEvaluation",
            {
                "evidence_gaps": ["F-003 实验室百分比数据暂无原始报告，禁止写入任何脚本或字幕。"],
                "conflicts": [],
                "unknowns_kept_unknown": ["F-003 24 小时保湿率百分比", "线下零售促销价"],
                "constraints_for_creative": [
                    "所有脚本仅允许使用 CL-001、CL-002 经 RP-1 审批通过后的温和肤感表达。",
                    "必须完整呈现翻盖打开 -> 挤压出料(EXTRUDED) -> 推开(SPREAD) -> 摊匀(THIN_LAYER) 物理连续性。",
                    "SH-006 必须为 Mia 正面自然光定格与清晰包装展示。",
                ],
            },
        )]

    if task_type == "TREATMENTS":
        t1_scenes = [
            {"scene_code": "S1", "beat": "晨光浴室静物英雄开场（SH-001）", "conflict": "换季肌肤干燥紧绷", "stakes": "需要一眼可信的温和润泽方案", "turn": "镜头推近 200ml 翻盖软管主体"},
            {"scene_code": "S2", "beat": "单手翻盖与手部开盖特写（SH-002）", "conflict": "沐浴后双手湿润难拧瓶盖", "stakes": "单手操作便利性决定日常复购", "turn": "清脆掀开透明翻盖"},
            {"scene_code": "S3", "beat": "前臂挤压膏体微距（SH-003 EXTRUDED）", "conflict": "担心质地过稀或过厚", "stakes": "第一眼膏体形态建立肤感信任", "turn": "乳白饱满膏体从管口丝滑挤出"},
            {"scene_code": "S4", "beat": "指腹推开过渡特写（SH-004 SPREAD）", "conflict": "传统乳液难推开易泛白", "stakes": "决定是否真正清爽易吸收", "turn": "膏体一抹化水、由厚渐薄延展"},
            {"scene_code": "S5", "beat": "肌肤水润薄层微距（SH-005 THIN_LAYER）", "conflict": "怕黏睡衣与假滑", "stakes": "呈现真实肌肤纹理与自然光泽", "turn": "细腻水光均匀覆盖且保留真实毛孔纹理"},
            {"scene_code": "S6", "beat": "Mia 正面微笑持瓶收尾（SH-006）", "conflict": "信息流广告易忘品牌", "stakes": "完成情绪共鸣与 L0 标签清晰记忆", "turn": "Mia 面向镜头自然微笑展示完整包装"},
        ]
        return [
            (
                "TreatmentCollection",
                {
                    "treatments": [
                        {
                            "treatment_id": "T1",
                            "title": "晨光浴室 · 三态质地真实叙事（推荐）",
                            "logline": "用 6 镜连贯自然光镜头，从单手掀盖、饱满挤出、指腹推开到真实水润薄层，最后由 Mia 正面微笑持瓶收尾。",
                            "beats": [s["beat"] for s in t1_scenes],
                            "claims_used": ["CL-001", "CL-002"],
                            "asset_gaps": ["PERSONA_MASTER(Mia)", "BACKGROUND(暖白极简浴室)", "PRODUCT_VISUAL(开盖挤压软管+三态图谱)"],
                            "feasibility": "HIGH：动作物理链路清晰，三态材质独立可控，SH-006 正脸与 L0 标签可精确锁定。",
                        },
                        {
                            "treatment_id": "T2",
                            "title": "极简实验室光影 · 微距质感解剖",
                            "logline": "以高对比静物微距光影突出膏体流变美学，弱化人物出镜，聚焦产品形态与涂抹细节。",
                            "beats": ["静物轮廓光开场", "翻盖特写", "膏体拉丝微距", "玻璃板与手臂双推开", "水润高光定格", "产品全景收尾"],
                            "claims_used": ["CL-001"],
                            "asset_gaps": ["BACKGROUND(微距棚拍台)", "PRODUCT_VISUAL(三态图谱)"],
                            "feasibility": "MEDIUM：人物情感锚点偏弱，SH-006 人物一致性验证覆盖度不如 T1。",
                        },
                        {
                            "treatment_id": "T3",
                            "title": "晚间沐浴后 30 秒护肤仪式",
                            "logline": "围绕下班沐浴后的放松情绪，以暖黄夜灯浴室氛围呈现快速涂抹、即刻穿睡衣的舒适体验。",
                            "beats": ["雾气镜面开场", "拿取翻盖软管", "手臂挤出膏体", "轻柔推开", "抬手穿棉质袖口不黏腻", "暖光持瓶微笑"],
                            "claims_used": ["CL-001", "CL-002"],
                            "asset_gaps": ["PERSONA_MASTER(Mia)", "BACKGROUND(暖黄夜灯浴室)", "PRODUCT_VISUAL(三态图谱)"],
                            "feasibility": "MEDIUM：暖黄低照度环境容易引发多镜色温漂移（DeltaE 风险略高于 T1）。",
                        },
                    ]
                },
            ),
            (
                "ScriptCollection",
                {
                    "scripts": [
                        {"treatment_id": "T1", "scenes": t1_scenes},
                        {"treatment_id": "T2", "scenes": t1_scenes[:3]},
                        {"treatment_id": "T3", "scenes": t1_scenes[:3]},
                    ]
                },
            ),
            (
                "CreativeShotList",
                {
                    "shots": [
                        {"shot_code": "SH-001", "duration_s": 2.0, "focus": "产品正面静物 HERO"},
                        {"shot_code": "SH-002", "duration_s": 2.0, "focus": "单手掀开翻盖动作"},
                        {"shot_code": "SH-003", "duration_s": 2.5, "focus": "挤压膏体 EXTRUDED 微距"},
                        {"shot_code": "SH-004", "duration_s": 3.0, "focus": "前臂推开 SPREAD 过渡"},
                        {"shot_code": "SH-005", "duration_s": 2.5, "focus": "摊匀薄层 THIN_LAYER 水光"},
                        {"shot_code": "SH-006", "duration_s": 3.0, "focus": "Mia 正面持瓶微笑与 L0 标签定格"},
                    ]
                },
            ),
        ]

    if task_type == "CREATIVE_DECISION":
        return [(
            "CreativeDecisionPack",
            {
                "scores": [
                    {
                        "treatment_id": "T1",
                        "dimensions": {
                            "audience_relevance": 9.2, "product_expression": 9.5, "claim_risk": 9.0,
                            "asset_gap": 8.5, "shot_generatability": 9.0, "cost": 9.0, "complexity": 8.8,
                        },
                    },
                    {
                        "treatment_id": "T2",
                        "dimensions": {
                            "audience_relevance": 7.6, "product_expression": 8.8, "claim_risk": 9.0,
                            "asset_gap": 8.2, "shot_generatability": 8.0, "cost": 8.5, "complexity": 8.0,
                        },
                    },
                    {
                        "treatment_id": "T3",
                        "dimensions": {
                            "audience_relevance": 8.8, "product_expression": 8.4, "claim_risk": 8.8,
                            "asset_gap": 7.8, "shot_generatability": 7.5, "cost": 8.0, "complexity": 7.6,
                        },
                    },
                ],
                "recommended_treatment_id": "T1",
                "rationale": "T1 在晨光暖白均匀光照下色温稳定性最高，完整覆盖三态材质图谱与 SH-006 正脸定格，预算和返工率最优。",
                "risks": ["SH-003/004 需严格绑定 EXTRUDED/SPREAD 独立材质图，避免模型将翻盖软管幻觉成按压泵头。"],
            },
        )]

    if task_type == "DIRECTOR_PACKAGE":
        return [
            (
                "DirectorPackage",
                {
                    "selected_treatment_id": "T1",
                    "product": {"name": product_name, "packaging_type": "flip_top_squeeze"},
                    "audience": {"primary": "25-35岁一二线城市精致通勤女性"},
                    "creative": {"title": "晨光浴室 · 三态质地真实叙事", "aspect": "9:16", "duration_s": 15},
                    "script": {"scene_count": 6, "shot_count": 6},
                    "persona": {"name": "Mia", "immutable": ["25-30岁东亚女性", "自然淡妆", "齐肩柔和深棕发"]},
                    "scene": {"location": "极简晨光暖白浴室大理石台面", "occupancy": "EMPTY"},
                    "product_visual": {"views": ["FRONT", "BACK", "CAP_OPEN", "LABEL_L0"], "material_states": ["EXTRUDED", "SPREAD", "THIN_LAYER"]},
                    "action": {"allowed": ["FLIP_OPEN_CAP", "SQUEEZE_TUBE", "SPREAD_ON_SKIN", "SMOOTH_EVEN_LAYER"], "forbidden": ["PUMP_PRESS"]},
                    "shot_strategy": {"budget_cap_fen": 16000, "sh006_front_face_locked": True},
                },
            ),
            (
                "AssetWorkOrderPlan",
                {
                    "items": [
                        {
                            "item_id": "wo-persona-mia",
                            "asset_type": "PERSONA_MASTER",
                            "agent_id": "A4",
                            "operation": "CREATE_OR_COMPLETE",
                            "requirements": {"persona_name": "Mia", "aspect": "9:16"},
                            "depends_on": [],
                            "acceptance": ["正面人脸稳定（SH-006）", "含手部与前臂参考"],
                            "estimated_cost_fen": 120,
                        },
                        {
                            "item_id": "wo-bg-bathroom",
                            "asset_type": "BACKGROUND",
                            "agent_id": "A5",
                            "operation": "CREATE_OR_COMPLETE",
                            "requirements": {"location": "晨光暖白极简浴室", "scene_occupancy": "EMPTY"},
                            "depends_on": [],
                            "acceptance": ["纯空景无人物", "光照色温一致"],
                            "estimated_cost_fen": 90,
                        },
                        {
                            "item_id": "wo-product-lotion",
                            "asset_type": "PRODUCT_VISUAL",
                            "agent_id": "A6",
                            "operation": "CREATE_OR_COMPLETE",
                            "requirements": {"packaging_type": "flip_top_squeeze", "sku": "SKU-LOTION-FLIP200"},
                            "depends_on": [],
                            "acceptance": ["含 FRONT/CAP_OPEN/LABEL_L0", "绑定 EXTRUDED/SPREAD/THIN_LAYER 三态图谱"],
                            "estimated_cost_fen": 150,
                        },
                    ]
                },
            ),
        ]

    if task_type == "PERSONA":
        return [
            ("PersonaDesign", {"persona_name": "Mia", "identity_traits": ["25-30岁东亚女性", "自然清透淡妆", "齐肩柔和深棕发"], "views": ["FRONT", "LEFT_PROFILE", "HAND", "FOREARM"], "rights_constraints": ["商业广告清权", "仅限本品牌 Campaign 使用"]}),
            ("CharacterSheetPlan", {"panels": ["FRONT", "LEFT_PROFILE", "RIGHT_PROFILE", "FACE_CLOSEUP", "HAND", "FOREARM"]}),
        ]

    if task_type == "SCENE":
        return [
            ("BackgroundDesign", {"location": "晨光暖白极简浴室台面", "layout": "浅灰白大理石台面 + 左侧磨砂窗自然光 + 后景素色瓷砖", "lighting": "5200K 柔和晨光侧逆光", "panels": ["MASTER", "WIDE", "COUNTER_CLOSEUP"]}),
            ("AnchorMapPlan", {"anchors": [{"name": "marble_counter", "position": "bottom_center"}, {"name": "frosted_window", "position": "left_mid"}]}),
            ("LightingPlan", {"setups": [{"name": "morning_key", "kelvin": 5200, "direction": "left_45"}]}),
        ]

    if task_type == "PRODUCT_VISUAL":
        return [
            ("ProductVisualPlan", {"sku": "SKU-LOTION-FLIP200", "views": ["FRONT", "BACK", "45_DEG", "CAP_OPEN", "LABEL_L0"], "label_policy": "L0_ORIGINAL_ONLY"}),
            ("PackagingViews", {"views": ["FRONT", "BACK", "45_DEG", "CAP_OPEN"]}),
            (
                "MaterialStateAtlasPlan",
                {
                    "states": [
                        {"state_kind": "EXTRUDED", "description": "翻盖软管口挤出的乳白饱满膏体"},
                        {"state_kind": "SPREAD", "description": "指腹在前臂皮肤推开的丝滑过渡膏体"},
                        {"state_kind": "THIN_LAYER", "description": "摊匀后呈现自然水光与真实肌理的薄层"},
                    ]
                },
            ),
            ("LabelManifest", {"label_source": "L0", "regions": [{"region": "front_center", "protected": True}]}),
        ]

    if task_type == "ACTION":
        return [
            (
                "ActionBlueprint",
                {
                    "shots": [
                        {"shot_code": "SH-001", "action_id": "STATIC_HERO", "product_state_from": "CAP_CLOSED", "product_state_to": "CAP_CLOSED", "description": "静物缓慢推镜"},
                        {"shot_code": "SH-002", "action_id": "FLIP_OPEN_CAP", "product_state_from": "CAP_CLOSED", "product_state_to": "CAP_OPEN", "description": "右手拇指轻掀透明翻盖"},
                        {"shot_code": "SH-003", "action_id": "SQUEEZE_TUBE", "product_state_from": "CAP_OPEN", "product_state_to": "EXTRUDED", "description": "轻挤软管在前臂挤出乳白膏体"},
                        {"shot_code": "SH-004", "action_id": "SPREAD_ON_SKIN", "product_state_from": "EXTRUDED", "product_state_to": "SPREAD", "description": "指腹顺着前臂轻柔推开膏体"},
                        {"shot_code": "SH-005", "action_id": "SMOOTH_EVEN_LAYER", "product_state_from": "SPREAD", "product_state_to": "THIN_LAYER", "description": "推匀形成自然水润薄层"},
                        {"shot_code": "SH-006", "action_id": "HOLD_AND_SMILE", "product_state_from": "CAP_CLOSED", "product_state_to": "CAP_CLOSED", "description": "Mia 正面自然微笑持瓶定格"},
                    ]
                },
            ),
            ("MotionReferencePlan", {"references": [{"shot_code": "SH-003", "motion": "slow_macro_squeeze"}]}),
        ]

    if task_type == "STORYBOARD":
        avail = params.get("available_assets") or {}
        refs: list[dict[str, str]] = []
        for role_key, info in avail.items():
            if isinstance(info, dict) and info.get("version_id"):
                panels = info.get("panels") or ["FRONT"]
                refs.append({"role": str(role_key), "asset_version_id": str(info["version_id"]), "panel_code": str(panels[0])})
        if not refs:
            refs = [{"role": "PRODUCT_VISUAL", "asset_version_id": "v-placeholder", "panel_code": "FRONT"}]
        shot_specs = [
            ("SH-001", "S1", 2.0, "CLOSE_UP", "晨光大理石台面产品正面推镜", "STATIC_HERO", "CAP_CLOSED", "CAP_CLOSED", True),
            ("SH-002", "S2", 2.0, "CLOSE_UP", "单手掀开翻盖动作特写", "FLIP_OPEN_CAP", "CAP_CLOSED", "CAP_OPEN", True),
            ("SH-003", "S3", 2.5, "MACRO", "翻盖管口挤压乳白膏体至前臂", "SQUEEZE_TUBE", "CAP_OPEN", "EXTRUDED", False),
            ("SH-004", "S4", 3.0, "MACRO", "指腹将膏体在前臂推开过渡", "SPREAD_ON_SKIN", "EXTRUDED", "SPREAD", False),
            ("SH-005", "S5", 2.5, "MACRO", "前臂水润薄层与真实皮肤纹理", "SMOOTH_EVEN_LAYER", "SPREAD", "THIN_LAYER", False),
            ("SH-006", "S6", 3.0, "MEDIUM_CLOSE_UP", "Mia 正面微笑持瓶展示 L0 标签", "HOLD_AND_SMILE", "CAP_CLOSED", "CAP_CLOSED", True),
        ]
        return [
            ("Storyboard", {"shots": [{"shot_code": sc, "scene_code": snc, "duration_s": dur, "framing": fr, "description": desc} for sc, snc, dur, fr, desc, *_ in shot_specs]}),
            ("ShotReferenceMap", {"shots": [{"shot_code": sc, "references": refs} for sc, *_ in shot_specs]}),
            (
                "ShotPackageSet",
                {
                    "packages": [
                        {
                            "shot_code": sc, "duration_s": dur, "aspect": "9:16",
                            "camera": {"framing": fr, "movement": "gentle_push"},
                            "action": {"action_id": act, "product_state_from": sf, "product_state_to": st},
                            "references": refs, "claims": ["CL-001"],
                            "subtitle": {"lang": "zh-CN", "text": desc},
                            "ui_text": {"lang": "zh-CN", "text": ""},
                            "audio": {"dialogue": False, "voice_over": True},
                            "label": {"visible": lbl, "source": "L0"},
                        }
                        for sc, _snc, dur, fr, desc, act, sf, st, lbl in shot_specs
                    ]
                },
            ),
        ]

    raise ValueError(f"Unsupported task_type in PilotMockLlmGateway: {task_type}")


class PilotMockLlmGateway:
    """Deterministic local LLM gateway for zero-cost end-to-end A0-A9 workflow verification."""

    def complete(
        self,
        profile: gw.ProfileSnapshot,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
        request_key: str,
        timeout_s: float | None = None,
    ) -> gw.LlmResult:
        user_msg = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "{}")
        pack = json.loads(user_msg)
        text = _wrap(_pilot_artifacts(pack))
        return gw.LlmResult(
            text=text,
            input_tokens=420,
            output_tokens=680,
            cost_fen=0,
            latency_ms=12,
            model=profile.model or "pilot-mock-v1",
            profile_id=profile.id,
        )


def _ensure_mock_profile(s: Session, workspace_id: str) -> None:
    existing = s.scalar(
        select(StudioLlmProfile).where(
            StudioLlmProfile.workspace_id == workspace_id,
            StudioLlmProfile.is_workspace_default == 1,
        )
    )
    if existing is not None:
        return
    now = d.now_iso()
    s.add(
        StudioLlmProfile(
            id=d.new_id(),
            workspace_id=workspace_id,
            name="pilot-mock-default",
            preset="ollama_dev",
            base_url="http://127.0.0.1:11434/v1",
            model="pilot-mock-v1",
            secret_ref=None,
            is_workspace_default=1,
            params_json="{}",
            price_in_fen_per_mtok=0,
            price_out_fen_per_mtok=0,
            status="ACTIVE",
            created_at=now,
            updated_at=now,
        )
    )
    s.flush()


def advance_local(
    sessions: SessionFactory,
    campaign_id: str,
    *,
    mode: str = "live",
    max_steps: int = 12,
) -> dict[str, Any]:
    """Advance the A0-A9 Director workflow in-process without needing an external Temporal server."""
    use_mock = mode.strip().lower() == "mock"
    gateway: Any = PilotMockLlmGateway() if use_mock else gw.LlmGateway()
    executed: list[dict[str, Any]] = []
    bounded = max(1, min(int(max_steps), 20))

    if use_mock:
        with sessions() as s:
            camp = s.get(StudioCampaign, campaign_id)
            if camp is not None:
                _ensure_mock_profile(s, camp.workspace_id)

    last_step: dict[str, Any] = {}
    for _ in range(bounded):
        with sessions() as s:
            step = orch.advance(s, campaign_id)
        last_step = step
        ready_ids = list(step.get("ready") or [])
        if not ready_ids or step.get("status") in ("WAITING_HUMAN", "COMPLETED", "BLOCKED"):
            break
        any_progressed = False
        for task_id in ready_ids:
            outcome = rt.run_task(sessions, task_id, gateway=gateway)
            executed.append(outcome)
            if outcome.get("status") == "SUCCEEDED":
                any_progressed = True
        if not any_progressed:
            with sessions() as s:
                last_step = orch.advance(s, campaign_id)
            break

    return {
        "mode": "mock" if use_mock else "live",
        "workflow_step": last_step,
        "executed": executed,
    }
