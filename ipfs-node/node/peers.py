"""Общение с другими нодами по HTTP"""
import logging
import threading
import time
import requests
from node.chunks import make_cid
log = logging.getLogger(__name__)
#ожидание ответа для обычных быстрых запросов
TIMEOUT = 3
#пока сосед скачивает к себе весь файл, ждём подольше
REPLICATE_TIMEOUT = 60
#для приведения сетевого адреса узла к единому стандартному виду
def clean_address(address: str) -> str:
    # "http://node:8000/" и "http://node:8000" - одна и та же нода
    return address.strip().rstrip("/")


class Peers:
    """адреса соседних нод.
    список меняют обработчики запросов и фоновый поток одновременно,
    поэтому все обращения идут через lock
    """
    def __init__(self, self_address: str, addresses: list[str]):
        self.self_address = self_address
        self._lock = threading.Lock()
        self._addresses: set[str] = set()
        #кто не ответил в последний раз. совсем их не выкидываем, так как нода могла
        #перезапускаться. таких спрашиваем в последнюю очередь
        self._dead: set[str] = set()
        for address in addresses:
            self.add(address)

#добавляем нового соседа
    def add(self, address: str) -> bool:
        address = clean_address(address)
        if not address or address == self.self_address:
            return False
        with self._lock:
            if address in self._addresses: #нет ли этого адреса в нашем списке
                return False
            self._addresses.add(address)
        log.info("новая нода в сети: %s", address)
        return True

#соседняя нода не ответила на запрос
    def mark_dead(self, address: str) -> None:
        with self._lock:
            if address in self._dead:
                return
            self._dead.add(address)
        log.warning("нода %s не отвечает", address)

#запрос к соседу прошел успешно
    def mark_alive(self, address: str) -> None:
        with self._lock:
            if address not in self._dead:
                return
            self._dead.discard(address)
        log.info("нода %s снова на связи", address)

#отдать всех известных соседей по алфавиту
    def all(self) -> list[str]:
        with self._lock:
            return sorted(self._addresses)
        
#сначала живые, потом спящие
    def alive_first(self) -> list[str]:
        with self._lock:
            return sorted(self._addresses - self._dead) + sorted(self._dead)

#отдать только недоступных соседей
    def dead(self) -> list[str]:
        with self._lock:
            return sorted(self._dead)


def fetch_from_peers(peers: Peers, kind: str, cid: str):
    """обходит соседей по очереди, пока кто-нибудь не отдаст данные
    local_only=true нужен, чтобы сосед искал только у себя, иначе две ноды
    без нужного блока гоняли бы друг другу один и тот же запрос бесконечно
    """

    #цикл берет из этого списка по одному адресу за раз и пытается скачать блок у него
    for peer in peers.alive_first():
        try:
            #отправляет обычный HTTP GET-запрос и сохраняет ответ соседа в переменную resp
            resp = requests.get(f"{peer}/{kind}/{cid}", params={"local_only": "true"}, timeout=TIMEOUT)
        except requests.RequestException: #ловит любую сетевую ошибку
            peers.mark_dead(peer)
            continue #идем опрашивать другого
        if resp.status_code != 200:
            continue
        #проверяем, что прислали именно то, что просили
        if make_cid(resp.content) != cid:
            log.warning("нода %s прислала данные, которые не совпадают с CID %s", peer, cid)
            continue
        return resp.content
    return None

#репликация файла на соседние узлы
#вернет список строк адресов тех соседей, которые успешно скачали файл к себе
def ask_to_replicate(peers: Peers, cid: str) -> list[str]:
    #просит каждого соседа скачать файл к себе. возвращает тех, у кого получилось
    done = []
    for peer in peers.alive_first():
        try:
            #отправляем HTTP POST-запрос
            resp = requests.post(f"{peer}/replicate/{cid}", timeout=REPLICATE_TIMEOUT)
        except requests.RequestException as e:
            log.warning("не смог отправить файл %s на %s: %s", cid, peer, e)
            peers.mark_dead(peer)
            continue
        if resp.status_code == 200:
            done.append(peer)
        else:
            log.warning("нода %s не смогла скачать файл %s: %s", peer, cid, resp.text)
    return done

#самообнаружения узлов в сети
def exchange_peers(peers: Peers) -> None:
    """сообщает о себе всем известным нодам и забирает их списки соседей.
    так новая нода, которая знает хотя бы одного соседа, через пару кругов
    становится известна всей сети. заодно видно, кто из соседей жив:
    здесь обходим всех, в том числе недоступных, чтобы заметить, когда они вернутся
    """
    for peer in peers.all():
        try:
            #отправляем соседу HTTP POST-запрос. в формате JSON передаем нашу визитку
            resp = requests.post(f"{peer}/peers", json={"address": peers.self_address}, timeout=TIMEOUT)
            resp.raise_for_status() #выбросет искл, если плохой код ошибки
        except requests.RequestException: #нода молчит
            peers.mark_dead(peer)
            continue
        peers.mark_alive(peer)
        #достает из этого словаря список адресов всех узлов, которых знает этот сосед
        for address in resp.json()["peers"]:
            peers.add(address)

#функция бесконечного цикла обнаружения
def discovery_loop(peers: Peers, interval: float) -> None:
    while True:
        try:
            exchange_peers(peers)
        except Exception:
            # фоновый поток не должен умирать из-за одной странной ошибки
            log.exception("ошибка при обмене списком нод")
        time.sleep(interval)
