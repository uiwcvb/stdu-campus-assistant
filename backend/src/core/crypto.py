import base64
import hashlib
import json

from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes

def encrypt_password(password: str, modulus_hex: str, exponent_hex: str = "10001") -> str:
    """
    精准复刻 STDU CAS 前端的 RSAUtils.encryptedString 行为。

    注意：这里不是标准 PKCS#1 v1.5 / OAEP，而是前端 security.js 里的
    “字符串倒序 + 原始 RSA 分块模幂 + 十六进制输出”。

    关键兼容细节：
    1. 明文先倒序
    2. 按 JS charCodeAt 得到字符码
    3. 按 key.chunkSize 进行零填充分块
    4. 每两个字节按小端方式拼成一个 16-bit digit
    5. 对整个块做 raw RSA: block^e mod n
    6. 输出为不补齐长度的小写 hex；多块之间以空格连接
    """
    reversed_password = password[::-1]

    modulus = int(modulus_hex, 16)
    exponent = int(exponent_hex, 16)

    # JS: this.chunkSize = 2 * biHighIndex(this.m)
    # biHighIndex = floor((bit_length - 1) / 16)
    high_index = (modulus.bit_length() - 1) // 16
    chunk_size = 2 * high_index
    if chunk_size <= 0:
        raise ValueError("invalid RSA chunk size")

    char_codes = [ord(ch) for ch in reversed_password]
    while len(char_codes) % chunk_size != 0:
        char_codes.append(0)

    blocks: list[str] = []
    for offset in range(0, len(char_codes), chunk_size):
        block_codes = char_codes[offset: offset + chunk_size]

        block_value = 0
        digit_index = 0
        for i in range(0, len(block_codes), 2):
            low = block_codes[i]
            high = block_codes[i + 1] if i + 1 < len(block_codes) else 0
            digit = low + (high << 8)
            block_value += digit << (16 * digit_index)
            digit_index += 1

        crypt_value = pow(block_value, exponent, modulus)
        blocks.append(format(crypt_value, "x"))

    return " ".join(blocks)


def _derive_key(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8")).digest()


def encrypt_secret(value: str, secret: str) -> str:
    key = _derive_key(secret)
    nonce = get_random_bytes(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(value.encode("utf-8"))
    payload = {
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "tag": base64.b64encode(tag).decode("ascii"),
    }
    return base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")


def decrypt_secret(value: str, secret: str) -> str:
    key = _derive_key(secret)
    payload = json.loads(base64.b64decode(value).decode("utf-8"))
    cipher = AES.new(
        key,
        AES.MODE_GCM,
        nonce=base64.b64decode(payload["nonce"]),
    )
    plaintext = cipher.decrypt_and_verify(
        base64.b64decode(payload["ciphertext"]),
        base64.b64decode(payload["tag"]),
    )
    return plaintext.decode("utf-8")

if __name__ == "__main__":
    # 测试一下加密逻辑
    test_modulus = "8411f4f7c920b9b08278c08c1b3c19f8f965d3ae96552f0a67367f6e1e5ee86bfe26df6b21eeb17a5b5a2b50c5ceb1cb77fd7d01f13f4d29b0eefd4031d7406f"
    test_pwd = "my_password"
    print(f"原密码: {test_pwd}")
    print(f"倒序后: {test_pwd[::-1]}")
    print(f"加密后: {encrypt_password(test_pwd, test_modulus)}")
