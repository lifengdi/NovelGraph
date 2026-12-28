"""建世界时写入"修仙"预设：18 类设定（5 组）、关系类型、一致性规则（4.1、16.4、5.6）。

schema_def.body 的格式（jsonb 不保证键顺序，所以字段用列表）：
{
  "group": "角色", "display": {"color": "#..."},
  "fields": [{"name": "灵根", "kind": "enum", "options": [...], "required": false, "indexed": false, "default": null}, ...],
  "refs": {...}
}
kind：text / longtext / number / enum / multi / bool / ref
"""
from __future__ import annotations

import json
import uuid

from sqlalchemy.ext.asyncio import AsyncConnection

from .. import db

GROUPS: list[tuple[str, list[str]]] = [
    ("角色", ["人物", "种族", "灵兽"]),
    ("组织与地理", ["势力", "地点"]),
    ("修炼体系", ["境界", "灵根", "功法", "神通"]),
    ("物品", ["法宝", "丹药", "材料", "符箓", "阵法", "傀儡", "货币"]),
    ("剧情与规则", ["大事件", "规则"]),
]

COLORS = {"人物": "#4f7cff", "种族": "#8a63d2", "灵兽": "#c06c3e", "势力": "#d24f4f", "地点": "#2f9e6e", "境界": "#b8860b",
          "灵根": "#3aa0a0", "功法": "#6a5acd", "神通": "#9b59b6", "法宝": "#c58b2a", "丹药": "#e67e22", "材料": "#7f8c8d",
          "符箓": "#d35400", "阵法": "#16a085", "傀儡": "#95a5a6", "货币": "#f1c40f", "大事件": "#e74c3c", "规则": "#34495e"}

_S = "enum"
FIELDS: dict[str, list[tuple]] = {
    "人物": [("灵根", _S, ["天灵根", "变异灵根", "真灵根（双）", "三灵根", "伪灵根"]), ("出身", "text"), ("身份", "text"), ("性格", "text"),
           ("阵营", _S, ["正道", "魔道", "散修", "妖族", "仙界", "中立"])],
    "势力": [("性质", _S, ["正道", "魔道", "散修", "商会", "家族", "异族", "仙庭"]), ("区域", "text"), ("最高战力", "text"), ("门风", "text")],
    "地点": [("所属", "text"), ("类型", _S, ["城镇", "宗门", "秘境", "险地", "遗迹", "战场"]), ("灵脉", _S, ["无", "一阶", "二阶", "三阶", "四阶", "五阶"])],
    "功法": [("品级", _S, ["黄阶", "玄阶", "地阶", "天阶", "仙阶"]), ("属性", "text"), ("适用境界", "text"), ("副作用", "text")],
    "法宝": [("品级", _S, ["法器", "灵器", "法宝", "灵宝", "通天灵宝", "仙器"]), ("来历", "text"), ("威能", "longtext")],
    "种族": [("分布", "text"), ("寿命", "text"), ("特性", "text"), ("与人族关系", _S, ["友好", "中立", "敌对", "时战时和"])],
    "灵兽": [("种类", "text"), ("阶位", _S, ["一阶", "二阶", "三阶", "四阶", "五阶", "六阶以上", "圣兽", "神兽"]), ("天赋", "text"), ("栖息地", "text")],
    "境界": [("所在界", _S, ["人界", "灵界", "仙界"]), ("序号", "number"), ("小境界", "text"), ("寿元", "text"), ("标志能力", "text"), ("突破条件", "longtext")],
    "灵根": [("修炼速度", "text"), ("比例", "text"), ("属性", "text")],
    "神通": [("类别", _S, ["攻击", "防御", "身法", "遁术", "辅助", "秘术"]), ("获得章", "number"), ("前置", "text"), ("代价", "text")],
    "丹药": [("适用", "text"), ("品阶", _S, ["下品", "中品", "上品", "极品"]), ("作用", "text"), ("价格", "text"), ("丹毒", "text")],
    "材料": [("用途", "text"), ("产地", "text"), ("年份", "text"), ("价格", "text")],
    "符箓": [("类别", _S, ["攻击", "防御", "身法", "逃命", "辅助"]), ("品阶", "text"), ("价格", "text")],
    "阵法": [("类别", _S, ["迷阵", "困阵", "杀阵", "聚灵阵", "传送阵", "护山大阵", "上古"]), ("阵眼", "text"), ("布阵者", "text")],
    "傀儡": [("等级", "text"), ("材质", "text"), ("能力", "text")],
    "货币": [("兑换", "text"), ("流通范围", "text")],
    "大事件": [("章节", "text"), ("地点", "text"), ("起因", "longtext"), ("结果", "longtext")],
    "规则": [("编号", "text"), ("适用范围", "text"), ("例外", "text")],
}

# 名称、双向、必须带区间、互斥、起点类型、终点类型、颜色
REL_TYPES = [
    ("师徒", False, True, False, ["人物"], ["人物"], "#4f7cff"),
    ("道侣", True, True, True, ["人物"], ["人物"], "#e84393"),
    ("敌对", True, True, False, [], [], "#d24f4f"),
    ("仇人", True, True, False, ["人物"], ["人物"], "#c0392b"),
    ("朋友", True, True, False, ["人物"], ["人物"], "#27ae60"),
    ("挚友", True, True, False, ["人物"], ["人物"], "#2ecc71"),
    ("知己", True, True, False, ["人物"], ["人物"], "#1abc9c"),
    ("兄弟", True, False, False, ["人物"], ["人物"], "#16a085"),
    ("战友", True, True, False, ["人物"], ["人物"], "#3498db"),
    ("恩情", True, False, False, [], [], "#f39c12"),
    ("同门", True, True, False, ["人物"], ["人物"], "#2980b9"),
    ("主仆", False, True, False, ["人物", "灵兽", "傀儡"], ["人物"], "#8e44ad"),
    ("所属", False, True, False, ["人物", "地点"], ["势力"], "#d35400"),
    ("位于", False, False, False, ["地点", "势力"], ["地点"], "#2f9e6e"),
    ("持有", False, True, False, ["人物", "势力"], ["法宝", "丹药", "材料", "符箓", "傀儡"], "#c58b2a"),
    ("本命", False, True, True, ["人物"], ["法宝"], "#e67e22"),
    ("修炼", False, True, False, ["人物"], ["功法", "神通"], "#6a5acd"),
    ("炼制", False, False, False, ["人物"], ["法宝", "丹药", "符箓", "阵法", "傀儡"], "#7f8c8d"),
    ("镇守", False, True, False, ["人物", "灵兽"], ["地点"], "#34495e"),
    ("契约", False, True, False, ["人物"], ["灵兽"], "#a0522d"),
]

REALM_ORDER = ["炼气", "筑基", "结丹", "元婴", "化神", "炼虚", "合体", "大乘", "渡劫", "真仙"]

RULES = [
    ("dead_reappears", {}, "error"),
    ("realm_regress", {"realm_order": REALM_ORDER, "allow_event_tags": ["跌境"]}, "warn"),
    ("item_after_destroyed", {}, "error"),
    ("age_mismatch", {"tolerance": 1}, "warn"),
    ("cross_realm_kill", {"max_gap": 1, "exempt_tag": "借外力"}, "warn"),
    ("foreshadow_overdue", {"grace_chapters": 10}, "info"),
    ("exclusive_overlap", {"relation_type": "道侣"}, "error"),
    ("similar_names", {"threshold": 88}, "info"),
    ("required_field", {"type": "人物", "field": "灵根"}, "info"),
]

DEFAULT_SETTINGS = {
    "sync": {"mode": "review", "threshold": 0.8, "scope": ["state", "relation", "map", "item", "event", "entity"]},
    "ai": {"extract_threshold": 0.6, "ask_scope": "book", "spoiler_guard": True, "prompts": {}},
    "encrypt_outline": False,
}


def field_list(spec: list[tuple]) -> list[dict]:
    out = []
    for f in spec:
        name, kind = f[0], f[1]
        out.append({"name": name, "kind": kind, "options": list(f[2]) if len(f) > 2 else [], "required": False,
                    "indexed": kind == "enum", "default": None})
    return out


async def seed_world_defaults(c: AsyncConnection, world: uuid.UUID, preset: str = "xianxia") -> None:
    rel_types = [{"name": n, "symmetric": s, "temporal": t, "exclusive": x, "src_types": a, "dst_types": b, "color": col}
                 for n, s, t, x, a, b, col in REL_TYPES]
    settings = dict(DEFAULT_SETTINGS, relation_types=rel_types if preset == "xianxia" else [],
                    realm_order=REALM_ORDER if preset == "xianxia" else [])
    await db.execute(c, "UPDATE world SET settings = settings || CAST(:s AS jsonb) WHERE id = :w", s=settings, w=world)
    groups = GROUPS if preset == "xianxia" else [("通用", ["人物", "地点", "势力", "物品", "大事件"])]
    for g, types in groups:
        for t in types:
            body = {"group": g, "display": {"color": COLORS.get(t, "#888")},
                    "fields": field_list(FIELDS.get(t, [("说明", "text")])) if preset == "xianxia" else [], "refs": {}}
            await db.execute(c, """INSERT INTO schema_def (id, world_id, type_name, parent, body, rev)
                                   VALUES (:id, :w, :t, NULL, CAST(:b AS jsonb), 1)""",
                             id=uuid.uuid4(), w=world, t=t, b=json.dumps(body, ensure_ascii=False))
    if preset == "xianxia":
        for tpl, params, sev in RULES:
            await db.execute(c, """INSERT INTO rule (id, world_id, template, params, severity, enabled)
                                   VALUES (:id, :w, :t, CAST(:p AS jsonb), :s, true)""",
                             id=uuid.uuid4(), w=world, t=tpl, p=json.dumps(params, ensure_ascii=False), s=sev)
