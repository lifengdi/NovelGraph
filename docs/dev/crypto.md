# 加密格式（浏览器 WebCrypto 与 Worker Python `cryptography` 必须逐字节一致）

依据 02 文档 6.2。所有二进制在 JSON 里用**标准 base64**（带 `=`）。UUID 一律小写、带连字符的 36 字符形式。

## 1. 原语

| 用途 | 算法 | 参数 |
|---|---|---|
| 口令 → KEK | Argon2id | m = 65536 KiB，t = 3，p = 1，输出 32 字节；salt 16 字节随机。参数存 `kdf_params = {"alg":"argon2id","m":65536,"t":3,"p":1}` |
| 恢复码 → 恢复密钥 | Argon2id | 同上，输入是 12 个 BIP39 英文词，小写、单个空格连接；salt 存 `recovery_salt` |
| 对称加密 | AES-256-GCM | nonce 12 字节随机；密文 = ciphertext ‖ 16 字节 tag（WebCrypto 默认格式；Python `AESGCM.encrypt` 输出相同） |
| 用户密钥对 | ECDH P-256 + ECDSA P-256 | 公钥存**未压缩原始点**（65 字节，0x04 开头）|
| 签名 | ECDSA P-256 + SHA-256 | 签名存 **IEEE P1363 格式**（r ‖ s，各 32 字节，共 64 字节）。Python 侧用 `decode_dss_signature/encode_dss_signature` 与 DER 互转 |
| 包裹 DEK | ECDH → HKDF-SHA256 → AES-KW（RFC 3394） | 见第 3 节 |
| 派生子密钥 | HKDF-SHA256 | salt 为空（0 字节），info 见下，输出 32 字节 |

## 2. 私钥密文（user_keypair）

明文 = UTF-8 JSON：`{"ecdh": "<pkcs8 base64>", "sign": "<pkcs8 base64>"}`（生成时 extractable=true 只为导出一次；解开后重新导入为不可导出）。

- `private_cipher` = AES-GCM(KEK, `private_nonce`, 明文, AAD = `"keypair|<user_id>|<key_no>"`)
- `recovery_cipher` = AES-GCM(恢复密钥, `recovery_nonce`, 明文, AAD = `"recovery|<user_id>|<key_no>"`)

安全码 = hex(SHA-256(ecdh_pub ‖ sign_pub))[0:40]（20 字节），显示时每 4 个字符一组、空格分隔。数据库会重算存进 `fingerprint`，**客户端必须自己从公钥重算，不信任服务端给的值**（N8）。

## 3. 包裹 DEK（world_key）

DEK = 32 字节随机（世界创建者浏览器生成，key_version = 1）。

给成员 U（其最新公钥 key_no = n）包裹：
1. 生成临时 ECDH P-256 密钥对 E；`ephemeral_pub` = E 的原始公钥（65 字节）。
2. `shared` = ECDH(E.priv, U.ecdh_pub)（32 字节 x 坐标；WebCrypto `deriveBits(256)`）。
3. `kw` = HKDF-SHA256(ikm = shared, salt = world_id 的 16 字节, info = `"novelgraph-wrap|<key_version>"`, 32 字节)。
4. `wrapped_dek` = AES-KW(kw, DEK)（40 字节）。
5. 签名消息 M = UTF-8 `"novelgraph-world-key|<world_id>|<user_id>|<key_version>|<recipient_key_no>|<b64(ephemeral_pub)>|<b64(wrapped_dek)>"`；`signature` = ECDSA(包裹者签名私钥, M)，P1363 64 字节。
6. 上传 `POST /worlds/{w}/keys`：`{user_id, key_version, recipient_key_no, ephemeral_pub, wrapped_dek, wrapper_key_no, wrapper_fingerprint, signature}`。

解包：先确认 `wrapper_is_owner`，用 `wrapper_sign_pub` 验签 M（验不过直接拒绝，R22），且包裹者安全码与本机记住的一致（N8）；再 ECDH(自己的 ecdh 私钥, ephemeral_pub) → 同样 HKDF → AES-KW 解包。

## 4. 子密钥

- `K_hash` = HKDF(DEK, info = `"body-hash"`) → HMAC-SHA256 密钥。`body_hash` = hex(HMAC(K_hash, UTF-8 正文))；段落哈希 = hex(HMAC(K_hash, UTF-8 段落文本))（段落 = 按 `\n\s*\n` 切分、去掉首尾空白后的非空块，序号从 0 开始）。
- `K_index` = HKDF(DEK, info = `"local-index"`) → AES-GCM 密钥（浏览器本地索引分片）。

## 5. AAD（所有部分用 `|` 连接后 UTF-8 编码）

| 密文 | AAD |
|---|---|
| `chapter.body_cipher` | `chapter|<chapter_id>|<book_id>|<key_version>|<body_rev>` |
| `chapter.summary_cipher` | `chapter.summary|<chapter_id>|<key_version>`（nonce 放在密文前 12 字节：`summary_cipher = nonce ‖ ct`，因为表里没有 summary_nonce 列）|
| `chapter_revision.body_cipher` | `revision|<chapter_id>|<version>|<key_version>` |
| `event.summary_cipher` | `event.summary|<event_id>|<key_version>` |
| `entity_state.note_cipher` | `state.note|<entity_id>|<chapter_id>|<key_version>` |
| `ai_conversation.cipher` | `conversation|<id>|<user_id>|<key_version>` |
| `ai_task.payload.cipher` | `task|<task_id>|0|<key_version>` |
| 问答回答第 i 块（i 从 1 开始）| `task|<task_id>|<i>|<key_version>` |
| `search_body` 结果 | `task|<task_id>|1|<key_version>`（明文是 JSON 列表 `[{chapter_id, offset, score}]`）|
| `ai_suggestion.target.cipher` | `suggestion|<task_id>|<attempt>|<seq>|<key_version>` |
| `summary` 建议的 `target.cipher` | **例外**：用 `chapter.summary|<chapter_id>|<key_version>`，服务端采纳时把 `nonce ‖ cipher` 直接写进 `chapter.summary_cipher` |
| 本地索引分片 | `index|<world_id>|<shard_no>`（用 K_index）|

`task_id` 是 bigserial：浏览器先调 `POST /worlds/{w}/ai/tasks/reserve` 拿到 id，再加密、提交。

## 6. 明文格式

- 正文：UTF-8 Markdown。
- 问答问题：JSON `{"question": "...", "scope": "book|world", "book_id": "...", "max_chapter": 123}`（scope、max_chapter 也明文放在 payload 外层，供服务端过滤召回）。
- 问答回答块：UTF-8 文本片段；最后一块之后网关发 `{"type":"done","sources":[...]}`（sources 是实体/章节 id，C 级）。

## 7. 测试向量

`docs/dev/crypto_vectors.json` 由 Worker 开发者用 Python 生成（固定的 DEK、密钥对、nonce、明文），前端单测用它校验：解包、验签、解密、body_hash 都要一致。
