"""Слепая подпись RSA (схема Чаума, хэш на полную длину модуля).

Зачем. Человек получает пропуск в обсуждение через Telegram: сервер видит, кто
его просит, и выдаёт один пропуск на человека. Но подписывает сервер
«ослеплённое» число: сам пропуск он не видит. Потом участник приходит с
пропуском и подписью, сервер проверяет подпись и пускает, но связать пропуск с
выдачей не может, даже если очень захочет. Ответы участника хранятся под
хэшем пропуска, а не под Telegram ID.

Клиентская половина (ослепить, снять ослепление) — в static/dialog.js. Обе
стороны обязаны считать fdh() одинаково: тест сверяет это на фиксированных
данных.

Ключ свой у каждого обсуждения: пропуск от одного не открывает другое.
"""

import functools
import hashlib
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

FDH_TAG = b"noosphere-pass-v1"
E = 65537
BITS = 2048


def new_key() -> tuple[str, int]:
    """Новый ключ обсуждения: (PEM закрытого ключа, модуль n)."""
    key = rsa.generate_private_key(public_exponent=E, key_size=BITS)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return pem, key.public_key().public_numbers().n


@functools.lru_cache(maxsize=64)      # разбор ключа стоит дороже самой подписи
def _numbers(pem: str) -> tuple[int, int]:
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    nums = key.private_numbers()
    return nums.public_numbers.n, nums.d


def fdh(token: bytes, n: int) -> int:
    """Хэш пропуска на полную длину модуля: SHA-256(тег || счётчик || пропуск),
    склеенные до k-1 байт, где k — длина модуля. Результат всегда меньше n."""
    k = (n.bit_length() + 7) // 8
    out = b""
    i = 0
    while len(out) < k - 1:
        out += hashlib.sha256(FDH_TAG + i.to_bytes(4, "big") + token).digest()
        i += 1
    return int.from_bytes(out[:k - 1], "big")


def sign_blinded(pem: str, blinded: int) -> int:
    n, d = _numbers(pem)
    if not 1 < blinded < n:
        raise ValueError("ослеплённое число вне диапазона")
    return pow(blinded, d, n)


def verify(n: int, token: bytes, sig: int) -> bool:
    if not 0 < sig < n:
        return False
    return pow(sig, E, n) == fdh(token, n)


def pass_id(token: bytes) -> str:
    """Под этим id хранятся ответы участника. Пропуск по нему не восстановить."""
    return hashlib.sha256(b"noo-pid" + token).hexdigest()


# --- клиентская половина на Python: только для тестов и демо -----------------

def blind(n: int, token: bytes) -> tuple[int, int]:
    while True:
        r = secrets.randbelow(n - 2) + 2
        try:
            r_inv = pow(r, -1, n)
        except ValueError:
            continue
        return (fdh(token, n) * pow(r, E, n)) % n, r_inv


def unblind(n: int, blind_sig: int, r_inv: int) -> int:
    return (blind_sig * r_inv) % n
