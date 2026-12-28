import plistlib
from datetime import datetime

import pytest

from novelgraph_worker import crypto as C
from novelgraph_worker import service
from novelgraph_worker.cli import main as cli_main
from novelgraph_worker.config import Config, load_config, save_config
from novelgraph_worker.localdb import VectorDB
from novelgraph_worker.login import LoginError, OwnerKeyChanged, do_login, refresh_all
from novelgraph_worker.pipelines.common import NameIndex, chunk_text
from novelgraph_worker.runner import Runner, in_window, parse_window
from novelgraph_worker.ws import ws_url

from helpers import PASS, TOKEN, WID, MockApp, MockWorld, Served


async def test_login_stores_keys(ks, world, cfg):
    async with Served(MockApp(world)) as s:
        r = await do_login(s.url, TOKEN, PASS, ks, cfg, save=False)
    assert r["worlds"] == {WID: [1]} and not r["warnings"]
    assert ks.device_token() == TOKEN
    assert ks.dek(WID, 1) == world.dek
    assert ks.private_keys()["key_no"] == 1
    assert ks.owner_fps()[WID]


async def test_login_wrong_passphrase(ks, world, cfg):
    async with Served(MockApp(world)) as s:
        with pytest.raises(LoginError):
            await do_login(s.url, TOKEN, "bad passphrase!!", ks, cfg, save=False)
    assert ks.device_token() is None


async def test_login_rejects_non_owner_wrapper_and_bad_signature(ks, cfg):
    w = MockWorld(wrapper_is_owner=False)
    async with Served(MockApp(w)) as s:
        r = await do_login(s.url, TOKEN, PASS, ks, cfg, save=False)
    assert r["worlds"] == {} and "not an owner" in r["warnings"][0]
    w2 = MockWorld()
    w2.keys_rows = [w2.wrap(1, sign=C.ec.generate_private_key(C.ec.SECP256R1()))]  # 签名者与公布的签名公钥不符
    async with Served(MockApp(w2)) as s:
        r = await do_login(s.url, TOKEN, PASS, ks, cfg, save=False)
    assert r["worlds"] == {} and "signature" in r["warnings"][0]


async def test_owner_fingerprint_change_blocks(ks, world, cfg):
    app = MockApp(world)
    async with Served(app) as s:
        await do_login(s.url, TOKEN, PASS, ks, cfg, save=False)
        world.o_ecdh = C.ec.generate_private_key(C.ec.SECP256R1())
        world.o_sign = C.ec.generate_private_key(C.ec.SECP256R1())
        world.keys_rows = [world.wrap(1)]
        from novelgraph_worker.client import ApiClient
        api = ApiClient(s.url, TOKEN)
        with pytest.raises(OwnerKeyChanged):
            await refresh_all(api, ks)
        res, _ = await refresh_all(api, ks, accept_new_owner=True)
        assert res == {WID: [1]}
        await api.aclose()


def test_cli_logout_status_and_service(ks, tmp_path, capsys):
    ks.set_device_token("t")
    assert cli_main(["logout"], ks=ks) == 0 and ks.device_token() is None
    assert cli_main(["status"], ks=ks) == 1
    assert cli_main(["install-service", "--dir", str(tmp_path)], ks=ks) == 0
    out = capsys.readouterr().out
    assert "launchctl bootstrap" in out
    pl = plistlib.loads((tmp_path / "com.novelgraph.worker.plist").read_bytes())
    assert pl["Label"] == "com.novelgraph.worker" and pl["RunAtLoad"] is True and pl["KeepAlive"] is True
    assert pl["EnvironmentVariables"]["OLLAMA_KEEP_ALIVE"] == "30m" and pl["EnvironmentVariables"]["OLLAMA_MAX_LOADED_MODELS"] == "2"
    assert cli_main(["uninstall-service", "--dir", str(tmp_path)], ks=ks) == 0
    assert not (tmp_path / "com.novelgraph.worker.plist").exists()


def test_service_functions(tmp_path):
    p, cmds = service.install(tmp_path, tmp_path / "logs", ["/bin/x", "run"])
    assert plistlib.loads(p.read_bytes())["ProgramArguments"] == ["/bin/x", "run"] and "bootstrap" in cmds[0]


def test_config_roundtrip():
    c = Config(server="https://a", night_window="00:00-07:00", num_ctx_extract=4096)
    save_config(c)
    c2 = load_config()
    assert (c2.server, c2.night_window, c2.num_ctx_extract, c2.model) == ("https://a", "00:00-07:00", 4096, "qwen3:8b")
    c2.apply_device_config({"model": "qwen3:14b", "night_window": ""})
    assert c2.model == "qwen3:14b" and c2.night_window == "00:00-07:00"


def test_ws_url():
    assert ws_url("https://a.com/") == "wss://a.com/worker/ws" and ws_url("http://h:8000") == "ws://h:8000/worker/ws"


def test_window_and_rules():
    assert in_window(parse_window("00:00-07:00"), datetime(2026, 1, 1, 3)) and not in_window(parse_window("00:00-07:00"), datetime(2026, 1, 1, 9))
    assert in_window(parse_window("22:00-06:00"), datetime(2026, 1, 1, 23)) and in_window(parse_window("22:00-06:00"), datetime(2026, 1, 1, 2))
    assert in_window(None, datetime.now())
    cfg = Config(night_window="00:00-07:00")
    r = Runner(cfg, None, None, None, None, now_fn=lambda: datetime(2026, 1, 1, 12), mem_fn=lambda: False)
    k = r.allowed_kinds()
    assert "ask" in k and "sync_chapter" in k and "extract_entities" not in k and "embed_body" in k
    r = Runner(cfg, None, None, None, None, now_fn=lambda: datetime(2026, 1, 1, 3), mem_fn=lambda: True)
    k = r.allowed_kinds()
    assert "ask" in k and "extract_entities" not in k and "embed_body" not in k and "export_full" in k
    r = Runner(cfg, None, None, None, None, now_fn=lambda: datetime(2026, 1, 1, 3), mem_fn=lambda: False)
    assert "extract_entities" in r.allowed_kinds()


@pytest.mark.parametrize("use_vec", [True, False])
def test_vector_db(use_vec):
    db = VectorDB(":memory:", use_vec=use_vec)
    if not use_vec:
        assert db.backend == "numpy"
    a, b = [1.0] + [0.0] * 1023, [0.0, 1.0] + [0.0] * 1022
    db.replace_chapter("w", "b1", "c1", 1, "h1", [(0, 1500, a)])
    db.replace_chapter("w", "b1", "c2", 20, "h2", [(0, 1500, b), (1500, 100, a)])
    assert db.chapter_hash("w", "c1") == "h1"
    r = db.search("w", a, k=2)
    assert r[0]["score"] == pytest.approx(1.0, abs=1e-5) and {x["chapter_id"] for x in r} <= {"c1", "c2"}
    r = db.search("w", a, k=5, max_chapter=10)
    assert [x["chapter_id"] for x in r] == ["c1"]  # 防剧透：no ≤ max_chapter
    db.replace_chapter("w", "b1", "c1", 1, "h1b", [])
    assert db.chapter_hash("w", "c1") is None
    db.delete_world("w")
    assert db.search("w", a) == []


def test_chunking():
    text = "\n\n".join("段" * 400 for _ in range(10))
    ch = chunk_text(text)
    assert all(e - s <= 1500 for s, e in ch) and ch[0][0] == 0 and ch[-1][1] == len(text)
    assert all(ch[i + 1][0] < ch[i][1] for i in range(len(ch) - 1))  # 相邻块重叠
    assert chunk_text("短") == [(0, 1)]


def test_name_index():
    idx = NameIndex([{"id": "1", "name": "沈砚", "aliases": ["砚先生"]}, {"id": "2", "name": "葛长老", "aliases": []}])
    assert idx.match("砚先生")["id"] == "1" and idx.match("葛长老。")["id"] == "2" and idx.match("沈") is None


def test_prompt_shrinks_entities_then_chunk():
    import json as _j
    from novelgraph_worker.pipelines.extract import MIN_ENTITIES, SCHEMA, build_messages, fits, shrink
    ents = [{"id": str(i), "name": f"实体名字{i}", "type": "人物", "aliases": ["别名甲", "别名乙"]} for i in range(300)]
    chunk = "甲" * 1500
    assert not fits(build_messages("entities", ents, [], chunk), 4096)
    out = shrink("entities", ents, [], chunk, 4096)
    assert all(fits(build_messages("entities", e, [], c), 4096) for e, c in out)
    assert len(out) == 1 and MIN_ENTITIES <= len(out[0][0]) < 300 and out[0][1] == chunk  # 先缩名单，块不动
    out = shrink("entities", ents, [], chunk, 1800)
    assert len(out) > 1 and "".join(c for _, c in out) == chunk  # 名单缩到下限仍超 → 拆块
    assert len(_j.dumps(SCHEMA)) > 0
