import functools  #чтобы заранее засунуть в функцию первый аргумент и не писать лишнюю обёртку
import json  
import logging  
import os  
import threading  
from contextlib import asynccontextmanager
from typing import Annotated 

from fastapi import FastAPI, HTTPException, Path, Query, Response, UploadFile  #сам сайт, ошибки, проверка адреса, ответ байтами и загруженный файл
from pydantic import BaseModel, Field  # описание json-ответа, по нему swagger рисует поля

from node import chunks  # нарезка, хэш и склейка, это тот файл который уже разбирали
from node import peers as p2p  # общение с соседними нодами, имя p2p чтобы не путать с переменной peers ниже
from node.storage import BLOCKS, MANIFESTS, make_storage  # blocks и manifests это два раздела хранилища, make_storage выбирает postgres или файлы

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("ipfs-node")  

#размер куска из окружения, если пусто то 256 кб
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", chunks.DEFAULT_CHUNK_SIZE)) 
#свой адрес, по которому до нас могут достучаться другие ноды
SELF_ADDRESS = p2p.clean_address(os.getenv("IPFS_SELF", "")) 
DISCOVERY_INTERVAL = float(os.getenv("DISCOVERY_INTERVAL", "10")) #пауза между обходами соседей

#хранилище создаётся один раз на всю жизнь процесса
storage = make_storage()  
#в IPFS_PEER можно перечислить несколько адресов через запятую
peers = p2p.Peers(SELF_ADDRESS, os.getenv("IPFS_PEER", "").split(","))  # список соседей

#правило для адреса в url: ровно 64 символа, цифры и a-f
Cid = Annotated[str, Path(pattern="^[0-9a-f]{64}$", description="sha256 содержимого в hex")]  
LocalOnly = Annotated[bool, Query(description="Искать только у себя и не спрашивать соседей")]  
@asynccontextmanager  #фоновый поиск соседей при старте
async def lifespan(app: FastAPI):
    if SELF_ADDRESS: #если свой адрес задан, есть смысл рассказывать о себе
        thread = threading.Thread(  #отдельный поток, сайт от этого не тормозит
            target=p2p.discovery_loop, args=(peers, DISCOVERY_INTERVAL), daemon=True 
        )
        thread.start()  #поехали знакомиться с соседями
    else:  #своего адреса нет
        log.warning("IPFS_SELF не задан, сообщать о себе другим нодам не будем")  #предупреждение в журнал, без адреса соседи не знают куда стучаться
    yield  #тут сервер работает, функция стоит на паузе пока его не выключат

app = FastAPI(  #создаёт приложение
    title="ipfs-node", #заголовок на странице docs
    version="1.0",# версия
    description=(  #абзац под заголовком
        "Узел упрощённого IPFS. Файл режется на чанки, каждый чанк хранится "
        "под своим CID (sha256), а список чанков лежит в манифесте. "
        "CID файла - это CID его манифеста."
    ),
    lifespan=lifespan, 
)

class UploadResult(BaseModel):  #форма json после загрузки файла
    cid: str = Field(description="CID манифеста, по нему файл потом и скачивается") #хэш манифеста
    size: int #сколько байт было в файле
    chunks: int #на сколько кусков разрезали
    replicated_to: list[str] = Field(description="ноды, которые успели скопировать файл к себе")  
class PeerAddress(BaseModel):  
    #пускает только строки которые начинаются с http:// или https://
    address: str = Field(pattern="^https?://", examples=["http://ipfs-node-3:8000"])  
class PeerList(BaseModel):  #ответ кто я и кого знаю
    address: str = Field(description="Адрес этой ноды") #свой адрес
    peers: list[str] = Field(description="Все ноды, о которых мы знаем") 
    unavailable: list[str] = Field(description="Те из них, кто не ответил в последний раз") #кто недавно не ответил


def peer_list() -> PeerList: #собирает ответ про соседей из текущего состояния
    #свой адрес, все, и отдельно кто молчит
    return PeerList(address=SELF_ADDRESS, peers=peers.all(), unavailable=peers.dead())  


def get_or_fetch(kind: str, cid: str):  # достать блок, kind это blocks или manifests
    """ищет у себя, а если нет, то у соседей, и сохраняет найденное у себя"""
    data = storage.get(kind, cid)  #сначала смотрим у себя
    if data is not None:  #нашли
        return data  #сразу отдаём, по сети не ходим
    data = p2p.fetch_from_peers(peers, kind, cid)  #у себя нет, спрашиваем соседей по очереди
    if data is not None:  #кто-то отдал
        storage.put(kind, cid, data)  #сохраняем себе, в следующий раз уже не спрашиваем
        log.info("скачал %s/%s у соседей и сохранил у себя", kind, cid[:12]) 
    return data #байты или None если нет ни у кого

def load_manifest(cid: str) -> dict:  
    raw = get_or_fetch(MANIFESTS, cid)  #байты манифеста, свои или чужие
    if raw is None: #нигде нет
        raise HTTPException(404, "манифест не найден ни у нас, ни у соседей")  #клиенту 404, сборку даже не начинаем
    return json.loads(raw)  #байты json превращаем в словарь с size и списком chunks


@app.put("/files", tags=["файлы"], summary="Загрузить файл")  #ручка PUT /files, подписи для swagger
def upload_file(file: UploadFile) -> UploadResult:  #на вход файл из формы, на выход json с адресом
    """режет файл на чанки, сохраняет их и манифест, возвращает CID.
    перед ответом нода просит всех известных соседей скопировать файл к себе,
    чтобы он не пропал, если эту ноду выключат
    """
    data = file.file.read()  #читаем весь файл в память
    parts = chunks.split_into_chunks(data, CHUNK_SIZE)  #режем на куски заданного размера

    cids = []  #сюда сложим адреса кусков в том же порядке
    for part in parts:  #каждый кусок отдельно
        part_cid = chunks.make_cid(part)  #адрес куска это его хэш
        storage.put(BLOCKS, part_cid, part)  #кладём кусок в хранилище блоков
        cids.append(part_cid)  #запоминаем адрес, порядок важен для склейки

    raw_manifest = chunks.manifest_to_bytes(chunks.build_manifest(cids, len(data), CHUNK_SIZE))  # словарь манифеста
    cid = chunks.make_cid(raw_manifest)  #адрес всего файла это хэш этих байтов
    storage.put(MANIFESTS, cid, raw_manifest) #сохраняем манифест под этим адресом
    log.info("загружен файл %s: %d байт, %d чанков", cid[:12], len(data), len(parts))  #запись в журнал

    replicated_to = p2p.ask_to_replicate(peers, cid) #просим соседей скачать файл к себе и ждём кто справился
    return UploadResult(cid=cid, size=len(data), chunks=len(parts), replicated_to=replicated_to)  #отдаём адрес, размер, число кусков и кому уехала копия
@app.get(  #ручка чтения
    "/files/{cid}", #в адресе сидит cid файла
    tags=["файлы"], #группа на странице docs
    summary="Скачать файл", # подпись рядом с адресом
    response_class=Response, #ответ будет сырыми байтами
    responses={200: {"content": {"application/octet-stream": {}}, "description": "Содержимое файла"}},  #подсказка swagger что при успехе придёт файл
)


def download_file(cid: Cid):  #cid проверяется правилом на 64 символа
    """Берёт манифест, собирает чанки (свои или у соседей) и склеивает файл."""
    manifest = load_manifest(cid)  # словарь со списком кусков
    try:  #склейка может упасть если куска нет
        data = chunks.assemble(manifest, functools.partial(get_or_fetch, BLOCKS))  
    except chunks.ChunkNotFoundError as e:  # куска нет ни у нас ни у соседей
        raise HTTPException(404, f"чанк {e.cid} не найден ни у нас, ни у соседей")  
    return Response(  #отдаём байты файла
        content=data,  #сами байты
        media_type="application/octet-stream",  #тип «просто файл, браузер не пытается показать его как страницу
        headers={"Content-Disposition": f'attachment; filename="{cid}"'}, 
    )


@app.get(  # ещё одна ручка чтения
    "/manifests/{cid}",  #отдать манифест по его адресу
    tags=["блоки и манифесты"],  #другая группа на странице
    summary="Получить манифест",  #подпись
    response_class=Response,  #снова сырые байты
    responses={200: {"content": {"application/json": {}}, "description": "Манифест"}},  # swagger знает что внутри json
)
def get_manifest(cid: Cid, local_only: LocalOnly = False):  # второй аргумент по умолчанию false, то есть соседей спрашивать можно
    # отдаём байты как есть, а не через json.loads/dumps, иначе у того,
    # кто их получит, может не сойтись хэш
    raw = storage.get(MANIFESTS, cid) if local_only else get_or_fetch(MANIFESTS, cid)  # local_only значит только своя база, иначе ещё и соседи
    if raw is None:  # нет
        raise HTTPException(404, "манифест не найден")  # 404
    return Response(content=raw, media_type="application/json")  # отдаём ровно те байты что лежали в базе, иначе хэш у получателя разъедется


@app.get(  # ручка одного куска
    "/blocks/{cid}",  # адрес одного блока
    tags=["блоки и манифесты"],  # та же группа
    summary="Получить один блок",  # подпись
    response_class=Response,  # байты
    responses={200: {"content": {"application/octet-stream": {}}, "description": "Содержимое блока"}},  # подсказка для страницы
)
def get_block(cid: Cid, local_only: LocalOnly = False):  # так же умеет режим только у себя
    """Этим пользуются другие ноды, когда им не хватает блока."""
    data = storage.get(BLOCKS, cid) if local_only else get_or_fetch(BLOCKS, cid)  # свой кусок или поиск по соседям
    if data is None:  # нигде нет
        raise HTTPException(404, "блок не найден")  # 404
    return Response(content=data, media_type="application/octet-stream")  # отдаём байты куска


@app.post("/replicate/{cid}", tags=["репликация"], summary="Скопировать файл к себе")  # сосед просит скачать к себе весь файл по адресу
def replicate(cid: Cid) -> dict:  # на выходе короткий json
    """Нода скачивает у соседей манифест и все чанки файла.
    Это вызывает нода, на которую только что загрузили файл.
    """
    manifest = load_manifest(cid)  # манифест приезжает от соседа и сразу сохраняется у нас
    missing = [c for c in manifest["chunks"] if get_or_fetch(BLOCKS, c) is None]  # для каждого куска качаем, в список попадают только те что так и не нашлись
    if missing:  # хоть один кусок потерялся
        raise HTTPException(404, f"не удалось скачать {len(missing)} из {len(manifest['chunks'])} чанков")  # говорим сколько не доехало
    return {"cid": cid, "chunks": len(manifest["chunks"])}  # всё на месте, возвращаем адрес и число кусков


@app.get("/peers", tags=["репликация"], summary="Список известных нод")  # просто показать кого знаем
def list_peers() -> PeerList:  # ответ формой PeerList
    return peer_list()  # свой адрес, все соседи, кто молчит


@app.post("/peers", tags=["репликация"], summary="Сообщить о новой ноде")  # чужая нода говорит я тут
def add_peer(peer: PeerAddress) -> PeerList:  # в теле запроса адрес, в ответе наш список
    """Нода сообщает о себе и в ответ получает список всех, кого мы знаем.
    Каждая нода делает это раз в DISCOVERY_INTERVAL секунд со всеми соседями.
    """
    address = p2p.clean_address(peer.address)  # прибираем адрес, слэш на конце не должен плодить дубли
    peers.add(address)  # добавляем если такой ещё не было и если это не мы сами
    # раз нода к нам пришла, значит она жива
    peers.mark_alive(address)  # снимаем отметку молчит, раз она только что написала
    return peer_list()  # отдаём всех кого знаем, так новая нода узнает остальных
