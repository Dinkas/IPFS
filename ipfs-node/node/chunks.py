"""Чанки, CID и манифесты"""
import hashlib
import json

DEFAULT_CHUNK_SIZE = 256 * 1024

#если какого-то куска нет
class ChunkNotFoundError(Exception):
    def __init__(self, cid: str):
        super().__init__(f"чанк {cid} не найден")
        self.cid = cid

#принимаем кусок данных и возвращаем cid
def make_cid(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

#разрезаем один набор байтов на список чанков
def split_into_chunks(data: bytes, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[bytes]:
    if chunk_size <= 0:
        raise ValueError("chunk_size должен быть больше нуля")
    return [data[i:i + chunk_size] for i in range(0, len(data), chunk_size)]


def build_manifest(chunk_cids: list[str], size: int, chunk_size: int) -> dict:
    return {
        "size": size,
        "chunk_size": chunk_size,
        "chunks": chunk_cids
    }

#превращаем словарь в цепочку байтов
#чтобы посчитать единый хэш
def manifest_to_bytes(manifest: dict) -> bytes:
    #словарь превращаем в JSON, а затем в байты
    #ключи по алфавиту и без пробелов
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()

#собираем исходный файл целиком
def assemble(manifest: dict, get_chunk) -> bytes:
    parts = [] #пустой список, куда будут складываться найденные кусочки байтов
    for cid in manifest["chunks"]:#цикл проходит по списку адресов
        chunk = get_chunk(cid) #приносит байты нужного куска по его сид
        if chunk is None:
            raise ChunkNotFoundError(cid)
        parts.append(chunk) #кусок найден, знач добавляем в конец списка

    data = b"".join(parts) #склеиваем все куски байтов из списка
    if len(data) != manifest["size"]:
        raise ValueError(f"собрали {len(data)} байт, а в манифесте написано {manifest['size']}")
    return data
