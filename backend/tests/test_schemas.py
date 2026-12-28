import yaml

from test_dom_common import mk_entity, setup_world, v


async def test_schema_crud_rev_and_report(admin):
    s = await setup_world(admin, "sch")
    p, ed, vw, st, ow = s["p"], s["editor"], s["viewer"], s["stranger"], s["owner"]
    lst = (await vw.get(f"{p}/schemas")).json()
    assert len(lst) == 18 and any(x["type_name"] == "人物" for x in lst)
    assert (await st.get(f"{p}/schemas")).status_code == 404
    r = await vw.post(f"{p}/schemas", json={"type_name": "典籍", "body": {}})
    assert r.status_code == 403
    r = await ed.post(f"{p}/schemas", json={"type_name": "典籍", "body": {"group": "物品", "fields": [{"name": "卷数", "kind": "number"}]}})
    assert r.status_code == 200 and r.json()["rev"] == 1
    assert (await ed.post(f"{p}/schemas", json={"type_name": "典籍", "body": {}})).status_code == 409
    e = await mk_entity(ed, p, "长春功", type_="典籍", attrs={"卷数": 3})
    # 改成必填 + 新字段：存量实体校验出报告，不改数据
    body = {"group": "物品", "fields": [{"name": "卷数", "kind": "number"}, {"name": "作者", "kind": "text", "required": True}]}
    r = await ed.put(f"{p}/schemas/典籍", json={"body": body}, headers={"If-Match": "1"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["rev"] == 2 and j["report"]["checked"] == 1 and j["report"]["invalid"] == 1
    assert j["report"]["items"][0]["errors"][0]["field"] == "作者"
    assert (await ed.get(f"{p}/entities/{e['id']}/raw")).json()["attrs"] == {"卷数": 3}
    r = await ed.put(f"{p}/schemas/典籍", json={"body": body}, headers={"If-Match": "1"})
    assert r.status_code == 409
    assert [x["rev"] for x in (await ed.get(f"{p}/schemas/典籍/revisions")).json()] == [2, 1]
    assert (await ed.get(f"{p}/schemas/典籍", params={"rev": 1})).json()["body"]["fields"][0]["name"] == "卷数"
    # 删除：owner 才行，且不能有设定在用
    assert (await ed.delete(f"{p}/schemas/典籍")).status_code == 403
    assert (await ow.delete(f"{p}/schemas/典籍")).status_code == 409
    await ed.delete(f"{p}/entities/{e['id']}")
    # 软删除的设定不算在用
    assert (await ow.delete(f"{p}/schemas/典籍")).status_code == 200
    assert (await ow.get(f"{p}/schemas/典籍")).status_code == 404


async def test_inheritance(admin):
    s = await setup_world(admin, "schi")
    p, ed = s["p"], s["editor"]
    await ed.post(f"{p}/schemas", json={"type_name": "物品X", "body": {"fields": [{"name": "品级", "kind": "enum", "options": ["上", "下"]}]}})
    r = await ed.post(f"{p}/schemas", json={"type_name": "法宝X", "parent": "物品X", "body": {"fields": [{"name": "威能", "kind": "text"}]}})
    assert r.status_code == 200
    assert {f["name"] for f in (await ed.get(f"{p}/schemas/法宝X")).json()["fields"]} == {"品级", "威能"}
    r = await ed.post(f"{p}/entities", json={"type": "法宝X", "name": "甲", "attrs": {"品级": "中"}})
    assert r.status_code == 422
    r = await ed.post(f"{p}/entities", json={"type": "法宝X", "name": "甲", "attrs": {"品级": "上"}})
    assert r.status_code == 200
    assert (await ed.post(f"{p}/schemas", json={"type_name": "Z", "parent": "没有", "body": {}})).status_code == 422


async def test_yaml_roundtrip(admin):
    s = await setup_world(admin, "schy")
    p, ed, ow, vw = s["p"], s["editor"], s["owner"], s["viewer"]
    text = """
type: 法宝Y
parent: 物品
display: {icon: sword, color: "#c58b2a"}
fields:
  品级:   {enum: [法器, 灵器, 法宝], indexed: true}
  威能:   {text: true}
  是否本命: {bool: true}
"""
    await ed.post(f"{p}/schemas", json={"type_name": "物品", "body": {"fields": []}})
    r = await ed.post(f"{p}/schemas/yaml", content=text.encode(), headers={"Content-Type": "application/x-yaml"})
    assert r.status_code == 200, r.text
    sv = r.json()["saved"][0]
    assert sv["type_name"] == "法宝Y" and sv["parent"] == "物品" and [f["kind"] for f in sv["body"]["fields"]] == ["enum", "text", "bool"]
    assert sv["body"]["fields"][0]["indexed"] is True
    r = await vw.get(f"{p}/schemas/法宝Y/yaml")
    assert r.status_code == 200
    doc = yaml.safe_load(r.text)
    assert doc["type"] == "法宝Y" and doc["fields"]["品级"]["enum"] == ["法器", "灵器", "法宝"]
    # 再上传同一份 = 新 rev
    r = await ed.post(f"{p}/schemas/yaml", content=r.content)
    assert r.json()["saved"][0]["rev"] == 2
    assert (await ed.post(f"{p}/schemas/yaml", content=b": : bad")).status_code == 422
    assert (await vw.post(f"{p}/schemas/yaml", content=text.encode())).status_code == 403
    # 含关系类型的 YAML 只有 owner 能传
    rel = text + "relation_types:\n  传承: {from: [人物], to: [法宝Y], temporal: true}\n"
    assert (await ed.post(f"{p}/schemas/yaml", content=rel.encode())).status_code == 403
    r = await ow.post(f"{p}/schemas/yaml", content=rel.encode())
    assert r.status_code == 200, r.text
    assert any(x["name"] == "传承" and x["temporal"] for x in (await ow.get(f"{p}/relation-types")).json())
    assert (await vw.get(f"{p}/schemas/yaml")).status_code == 200


async def test_relation_types(admin):
    s = await setup_world(admin, "schr")
    p, ed, ow = s["p"], s["editor"], s["owner"]
    cur = (await ed.get(f"{p}/relation-types")).json()
    assert any(x["name"] == "师徒" for x in cur)
    assert (await ed.put(f"{p}/relation-types", json=[])).status_code == 403
    new = [{"name": "结拜", "symmetric": True, "temporal": False, "exclusive": False, "src_types": ["人物"], "dst_types": ["人物"], "color": "#fff"}]
    # 删掉别的类型：没有关系在用，可以
    r = await ow.put(f"{p}/relation-types", json=new)
    assert r.status_code == 200 and len(r.json()) == 1
    a, b = await mk_entity(ed, p, "甲"), await mk_entity(ed, p, "乙")
    assert (await ed.post(f"{p}/relations", json={"src": a["id"], "dst": b["id"], "type": "结拜"})).status_code == 200
    r = await ow.put(f"{p}/relation-types", json=[{"name": "别的"}])
    assert r.status_code == 409
    assert (await ow.put(f"{p}/relation-types", json=[{"name": "x"}, {"name": "x"}])).status_code == 422
