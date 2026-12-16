"""ручки ноды без докера"""
import pytest
from fastapi.testclient import TestClient

from node import main
from node import peers as p2p
from node.chunks import build_manifest, make_cid, manifest_to_bytes, split_into_chunks
from node.storage import BLOCKS, MANIFESTS, FileStorage

@pytest.fixture
def client(tmp_path, monkeypatch):
    #подменяем хранилище на временную папку
    monkeypatch.setattr(main, "storage", FileStorage(str(tmp_path)))
    #очищаем список соседей
    monkeypatch.setattr(main, "peers", p2p.Peers("", []))
    # маленькие чанки, чтобы на коротких строках их было несколько
    monkeypatch.setattr(main, "CHUNK_SIZE", 4)
    return TestClient(main.app)
def upload(client: TestClient, data: bytes) -> dict:
    resp = client.put("/files", files={"file": ("test.bin", data)})
    assert resp.status_code == 200
    return resp.json()



#тесты для самой ipfs-ноды

def test_upload_and_download(client):
    body = upload(client, b"hello, ipfs!")
    assert body["size"] == 12
    assert body["chunks"] == 3

#скачиваем обратно по сид, ничего не изменилось
    resp = client.get(f"/files/{body['cid']}")
    assert resp.status_code == 200
    assert resp.content == b"hello, ipfs!"


def test_manifest_and_blocks(client):
    cid = upload(client, b"hello, ipfs!")["cid"]

    resp = client.get(f"/manifests/{cid}")
    assert make_cid(resp.content) == cid
    manifest = resp.json()
    assert manifest["chunks"] == [make_cid(b"hell"), make_cid(b"o, i"), make_cid(b"pfs!")]

    block = client.get(f"/blocks/{manifest['chunks'][1]}")
    assert block.content == b"o, i"


def test_same_file_same_cid(client):
    assert upload(client, b"same")["cid"] == upload(client, b"same")["cid"]


def test_unknown_cid(client):
    assert client.get(f"/files/{'0' * 64}").status_code == 404


def test_not_a_cid(client):
    # CID проверяется регуляркой ещё до того, как дойдёт до хранилища
    assert client.get("/blocks/hello").status_code == 422
    assert client.get(f"/files/{'G' * 64}").status_code == 422


def test_missing_data_is_taken_from_peer_and_saved(client, monkeypatch):
    # файл есть только "у соседа", у нас пусто
    data = b"this file lives on another node"
    parts = split_into_chunks(data, 4)
    cids = [make_cid(p) for p in parts]
    raw_manifest = manifest_to_bytes(build_manifest(cids, len(data), 4))
    file_cid = make_cid(raw_manifest)
    remote = dict(zip(cids, parts))
    remote[file_cid] = raw_manifest

    monkeypatch.setattr(p2p, "fetch_from_peers", lambda peers, kind, cid: remote.get(cid))

    resp = client.get(f"/files/{file_cid}")
    assert resp.content == data
    # теперь всё лежит и у нас
    assert main.storage.get(MANIFESTS, file_cid) == raw_manifest
    for cid in cids:
        assert main.storage.get(BLOCKS, cid) == remote[cid]


def test_local_only_does_not_ask_peers(client, monkeypatch):
    def fail(*args):
        raise AssertionError("с local_only к соседям ходить нельзя")

    monkeypatch.setattr(p2p, "fetch_from_peers", fail)
    resp = client.get(f"/blocks/{'0' * 64}", params={"local_only": True})
    assert resp.status_code == 404


def test_replicate_downloads_whole_file(client, monkeypatch):
    data = b"replicate me please"
    parts = split_into_chunks(data, 4)
    cids = [make_cid(p) for p in parts]
    raw_manifest = manifest_to_bytes(build_manifest(cids, len(data), 4))
    remote = dict(zip(cids, parts))
    remote[make_cid(raw_manifest)] = raw_manifest
    monkeypatch.setattr(p2p, "fetch_from_peers", lambda peers, kind, cid: remote.get(cid))

    resp = client.post(f"/replicate/{make_cid(raw_manifest)}")
    assert resp.status_code == 200
    for cid in cids:
        assert main.storage.get(BLOCKS, cid) is not None


def test_peer_registration(client):
    resp = client.post("/peers", json={"address": "http://ipfs-node-3:8000/"})
    assert resp.status_code == 200
    assert client.get("/peers").json()["peers"] == ["http://ipfs-node-3:8000"]


class FakeResponse:
    status_code = 200
    content = b"definitely not what you asked for"


def test_peer_with_wrong_data_is_ignored(monkeypatch):
    monkeypatch.setattr(p2p.requests, "get", lambda *args, **kwargs: FakeResponse())
    peers = p2p.Peers("", ["http://bad-node:8000"])
    assert p2p.fetch_from_peers(peers, BLOCKS, make_cid(b"real data")) is None


class BlockResponse:
    status_code = 200

    def __init__(self, content: bytes):
        self.content = content


def test_unreachable_peer_goes_to_the_end(monkeypatch):
    block = b"some block"
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if url.startswith("http://a-stopped"):
            raise p2p.requests.ConnectionError("нода выключена")
        return BlockResponse(block)

    monkeypatch.setattr(p2p.requests, "get", fake_get)
    # по алфавиту выключенная нода первая
    peers = p2p.Peers("", ["http://a-stopped:8000", "http://b-working:8000"])

    assert p2p.fetch_from_peers(peers, BLOCKS, make_cid(block)) == block
    assert peers.dead() == ["http://a-stopped:8000"]
    assert len(calls) == 2

    # второй раз рабочая нода спрашивается первой, до выключенной дело не доходит
    calls.clear()
    assert p2p.fetch_from_peers(peers, BLOCKS, make_cid(block)) == block
    assert calls == [f"http://b-working:8000/blocks/{make_cid(block)}"]

    peers.mark_alive("http://a-stopped:8000")
    assert peers.dead() == []


def test_peers_skip_self_and_duplicates():
    peers = p2p.Peers("http://me:8000", ["http://me:8000", "http://a:8000/", " http://a:8000", ""])
    assert peers.all() == ["http://a:8000"]
