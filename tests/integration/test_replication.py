"""загрузили на ноду 1, выключили её, скачали с ноды 2
"""
import os
import shutil
import subprocess
import time

import pytest
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NODE1 = "http://localhost:8001"
NODE2 = "http://localhost:8002"
def run(*command: str) -> None:
    subprocess.run(command, cwd=ROOT, check=True)
def wait_for(url: str, timeout: float = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(f"{url}/peers", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(1)
    raise RuntimeError(f"{url} так и не поднялся за {timeout} секунд")

@pytest.fixture(scope="module")
def cluster():
    if shutil.which("docker") is None:
        pytest.skip("docker не установлен")
    run("docker", "compose", "up", "-d", "--build")
    wait_for(NODE1)
    wait_for(NODE2)
    yield
    # возвращаем ноду 1 обратно, чтобы после теста всё работало как раньше
    run("docker", "start", "ipfs-node-1")


def test_file_survives_when_node1_is_stopped(cluster):
    #чуть больше мегабайта случайных байт. чанков много, последний неполный
    original = os.urandom(1024 * 1024 + 123) #4 полных + 1

#загружаем на первую ноду
    resp = requests.put(f"{NODE1}/files", files={"file": ("random.bin", original)}, timeout=60)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    cid = body["cid"] #запоминаем сид
    assert "http://ipfs-node-2:8000" in body["replicated_to"] #скопировала ли она на вторую ноду файл

#останавливаем первую ноду
    run("docker", "stop", "ipfs-node-1") 

#просим вторую ноду отдать файл по его сид
    resp = requests.get(f"{NODE2}/files/{cid}", timeout=60)
    assert resp.status_code == 200, resp.text
    assert resp.content == original #сверяем побайтово полученный файл и оригинал
