import pytest

from node.chunks import (
    ChunkNotFoundError,
    assemble,
    build_manifest,
    make_cid,
    manifest_to_bytes,
    split_into_chunks,
)

#вспомогательная функция
def pack(data: bytes, chunk_size: int) -> tuple[dict, dict[str, bytes], str]:
    """то же самое, что делает нода при загрузке, только без хранилища"""
    parts = split_into_chunks(data, chunk_size)
    cids = [make_cid(p) for p in parts]
    blocks = dict(zip(cids, parts))
    manifest = build_manifest(cids, len(data), chunk_size)
    return manifest, blocks, make_cid(manifest_to_bytes(manifest))

#разбивка на чанки 

def test_split_into_equal_chunks(): 
    assert split_into_chunks(b"abcdef", 2) == [b"ab", b"cd", b"ef"]


def test_last_chunk_can_be_shorter():
    assert split_into_chunks(b"abcdefg", 3) == [b"abc", b"def", b"g"]


def test_small_file_is_one_chunk():
    assert split_into_chunks(b"hi", 1024) == [b"hi"]


def test_empty_file_has_no_chunks():
    assert split_into_chunks(b"", 4) == []


def test_chunks_glue_back_into_same_data():
    data = bytes(range(256)) * 100
    chunks = split_into_chunks(data, 1000) #25 кусков по 1000 байт + 600 байт
    assert all(len(c) == 1000 for c in chunks[:-1]) #все кроме последнего элемента
    assert b"".join(chunks) == data #склеиваем куски


def test_chunk_size_must_be_positive():
    with pytest.raises(ValueError):
        split_into_chunks(b"abc", 0)


#CID 

def test_cid_is_sha256_hex():
    assert make_cid(b"hello") == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"

  
def test_same_data_gives_same_cid(): #дважды прогоняем, нужно чтобы совпали сиды
    assert make_cid(b"some data") == make_cid(b"some data")


def test_one_byte_changes_cid():
    assert make_cid(b"some data") != make_cid(b"some datA") 

#порядок полей в словаре не должен влиять на итоговой вид манифеста
def test_manifest_bytes_do_not_depend_on_key_order():
    a = {"size": 1, "chunk_size": 2, "chunks": ["x"]}
    b = {"chunks": ["x"], "chunk_size": 2, "size": 1}
    assert manifest_to_bytes(a) == manifest_to_bytes(b)


def test_one_byte_changes_chunk_and_file_cid():
    data = b"a" * 10 + b"b" * 10 #aaaaaaaaaabbbbbbbbbb
    changed = b"a" * 10 + b"b" * 9 + b"c" #aaaaaaaaaabbbbbbbbbc
    manifest1, _, cid1 = pack(data, 10) #режем по 10 байт
    manifest2, _, cid2 = pack(changed, 10)
    #первый чанк одинаковый, второй поменялся, и весь файл тоже
    assert manifest1["chunks"][0] == manifest2["chunks"][0]
    assert manifest1["chunks"][1] != manifest2["chunks"][1]
    assert cid1 != cid2

#если загрузим в IPFS точно такой же файл ещё раз, он получит ровно такой же главный адрес
def test_same_file_gives_same_file_cid():
    assert pack(b"x" * 100, 7)[2] == pack(b"x" * 100, 7)[2]


#сборка по манифесту 

def test_assemble_returns_original():
    data = b"hello, this is a file for ipfs" * 50
    manifest, blocks, _ = pack(data, 64)
    assert assemble(manifest, blocks.get) == data


def test_assemble_keeps_chunk_order():
    # одинаковые чанки в манифесте встречаются два раза, хранятся один раз
    data = b"AAAABBBBAAAA"
    manifest, blocks, _ = pack(data, 4)
    assert len(blocks) == 2
    assert assemble(manifest, blocks.get) == data


def test_assemble_empty_file():
    manifest, blocks, _ = pack(b"", 4)
    assert assemble(manifest, blocks.get) == b""

# пропажа одного куска
def test_assemble_fails_if_chunk_is_missing():
    manifest, blocks, _ = pack(b"abcdefgh", 4)
    lost = manifest["chunks"][1]
    del blocks[lost]
    with pytest.raises(ChunkNotFoundError) as err:
        assemble(manifest, blocks.get)
    assert err.value.cid == lost


def test_assemble_checks_size(): #файл весит 8 байт и записываем ложный размер 100 
    manifest, blocks, _ = pack(b"abcdefgh", 4)
    manifest["size"] = 100
    with pytest.raises(ValueError):
        assemble(manifest, blocks.get)
