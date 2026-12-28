import pytest

from novelgraph_worker.config import Config
from novelgraph_worker.keystore import Keystore
from novelgraph_worker.localdb import VectorDB
from novelgraph_worker.ollama import Ollama

from helpers import MemoryKeyring, MockOllama, MockWorld, WID


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVELGRAPH_WORKER_HOME", str(tmp_path / "home"))


@pytest.fixture
def ks():
    return Keystore(MemoryKeyring())


@pytest.fixture
def world():
    return MockWorld()


@pytest.fixture
def cfg(tmp_path):
    return Config(server="http://x", export_dir=str(tmp_path / "exports"))


@pytest.fixture
def vdb():
    return VectorDB(":memory:")


def make_ollama(mock: MockOllama, cfg) -> Ollama:
    return Ollama(cfg.ollama_url, cfg.model, cfg.embed_model, cfg.keep_alive, transport=mock.transport())
