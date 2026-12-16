# fastapi-starter

[![CI](https://github.com/lunacymoon/fastapi-starter/actions/workflows/ci.yml/badge.svg)](https://github.com/lunacymoon/fastapi-starter/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

一個**小而完整**的 FastAPI 後端範本：用「書籤（bookmarks）+ 標籤（tags）」這個簡單的領域，示範一個可以直接上線的後端服務該有的分層架構、錯誤處理、日誌、測試與 CI/CD 工具鏈。

目標不是做一個大而全的框架，而是讓讀者在 **15 分鐘內讀完整個專案**，並且看得出每個設計決策的理由。

## 功能特色

- **FastAPI + Pydantic v2 + pydantic-settings**：型別安全的請求驗證與環境變數設定
- **SQLAlchemy 2.0 async + Alembic**：非同步 ORM，資料庫結構以 migration 管理
- **分層架構**：`api` → `services` → `repositories` → `models`，搭配 Unit of Work 管理交易
- **一致的錯誤格式**：所有錯誤（含 422 / 404 / 500）都回傳相同結構與機器可讀的錯誤代碼
- **Request ID**：每個請求都有 `X-Request-ID`，自動出現在回應標頭、錯誤內容與每一行日誌中
- **結構化 JSON 日誌**：可直接送進 Loki / Elasticsearch / CloudWatch 等日誌系統
- **`/health` 端點**：同時檢查資料庫連線，失敗時回傳 503，適合當 readiness probe
- **測試**：pytest + httpx `AsyncClient`，每個測試使用獨立的 in-memory SQLite，覆蓋率約 96%
- **工具鏈**：ruff（lint + format）、mypy（strict）、pre-commit、GitHub Actions、多階段 Docker（non-root）

## API 一覽

| 方法 | 路徑 | 說明 |
| --- | --- | --- |
| `GET` | `/health` | 健康檢查（含資料庫） |
| `POST` | `/api/v1/bookmarks` | 新增書籤 |
| `GET` | `/api/v1/bookmarks?page=1&size=20&tag=python&q=fastapi` | 分頁列表，可依標籤過濾、關鍵字搜尋 |
| `GET` | `/api/v1/bookmarks/{id}` | 取得單筆書籤 |
| `PATCH` | `/api/v1/bookmarks/{id}` | 部分更新（只更新有送出的欄位） |
| `DELETE` | `/api/v1/bookmarks/{id}` | 刪除書籤 |
| `GET` | `/api/v1/tags` | 列出使用中的標籤與書籤數量 |

啟動後可在 <http://localhost:8000/docs> 查看 Swagger UI。

### 錯誤回應格式

所有錯誤都長這樣，前端或其他服務只需要處理一種格式：

```json
{
  "error": {
    "code": "BOOKMARK_ALREADY_EXISTS",
    "message": "A bookmark with this URL already exists",
    "details": { "url": "https://example.org/" },
    "request_id": "6f1c2b0e9a8d4c1f8e7a6b5c4d3e2f10"
  }
}
```

| HTTP | `code` | 情境 |
| --- | --- | --- |
| 404 | `BOOKMARK_NOT_FOUND` / `NOT_FOUND` | 書籤不存在 / 路由不存在 |
| 405 | `METHOD_NOT_ALLOWED` | HTTP 方法不支援 |
| 409 | `BOOKMARK_ALREADY_EXISTS` | URL 重複 |
| 422 | `VALIDATION_ERROR` | 請求驗證失敗，`details` 會列出每個欄位的錯誤 |
| 500 | `INTERNAL_ERROR` | 未預期的錯誤（不會洩漏內部訊息，詳細內容只寫進日誌） |

## 架構

```mermaid
flowchart LR
    client([Client]) -->|HTTP| mw

    subgraph app[FastAPI app]
        mw[RequestContextMiddleware<br/>request id + access log]
        mw --> router[api/routes<br/>HTTP ↔ schemas]
        router -->|Depends| svc[services<br/>商業邏輯]
        svc --> uow[UnitOfWork<br/>交易邊界]
        uow --> repo[repositories<br/>資料存取]
        repo --> models[models<br/>SQLAlchemy ORM]
        router -.->|AppError| handlers[core/errors<br/>統一錯誤格式]
    end

    models --> db[(PostgreSQL<br/>tests: SQLite)]
```

請求的流向是單向的：**路由層**只處理 HTTP（解析參數、設定狀態碼），**服務層**負責商業規則並丟出領域錯誤（例如 `BookmarkNotFoundError`），**Repository** 只負責查詢與寫入、從不 commit，**Unit of Work** 決定交易何時提交或回滾。

## 專案結構

```text
fastapi-starter/
├── app/
│   ├── main.py                # create_app() 應用程式工廠
│   ├── api/
│   │   ├── deps.py            # 依賴注入：session factory → UoW → service
│   │   ├── router.py          # 彙整 /api/v1 路由
│   │   └── routes/
│   │       ├── bookmarks.py   # 書籤與標籤端點
│   │       └── health.py      # /health
│   ├── core/
│   │   ├── config.py          # Settings（pydantic-settings）
│   │   ├── errors.py          # 錯誤代碼、例外類別、例外處理器
│   │   ├── logging.py         # JSON formatter + request id contextvar
│   │   └── middleware.py      # 純 ASGI middleware（request id、access log）
│   ├── db/
│   │   ├── base.py            # DeclarativeBase、命名規則、UTCDateTime
│   │   ├── session.py         # async engine / sessionmaker
│   │   └── uow.py             # Unit of Work
│   ├── models/                # SQLAlchemy ORM models
│   ├── repositories/          # 資料存取層
│   ├── schemas/               # Pydantic 請求 / 回應模型
│   └── services/              # 商業邏輯
├── alembic/                   # 資料庫 migrations（async env）
├── tests/                     # pytest
├── Dockerfile                 # 多階段建置、non-root
├── docker-compose.yml         # api + migrate + postgres
├── Makefile
└── pyproject.toml
```

## 快速開始

### 方法一：Docker Compose（PostgreSQL）

```bash
docker compose up --build
```

Compose 會依序啟動 PostgreSQL → 執行 `alembic upgrade head` → 啟動 API。完成後：

```bash
curl http://localhost:8000/health

curl -X POST http://localhost:8000/api/v1/bookmarks \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://docs.python.org/3/", "title": "Python 官方文件", "tags": ["python", "docs"]}'

curl 'http://localhost:8000/api/v1/bookmarks?tag=python'
```

### 方法二：本機開發（SQLite，不需要 Docker）

需要 Python 3.9 以上。

```bash
make install          # 建立 .venv、安裝套件與 dev 工具、安裝 pre-commit hook
cp .env.example .env  # 可選，預設值即可使用
make run              # 執行 migration 並以 --reload 啟動
```

不使用 Make 的話：

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
alembic upgrade head
uvicorn app.main:create_app --factory --reload
```

> 本機開發時可設定 `LOG_JSON=false`，改用人類易讀的日誌格式。

### 設定

所有設定都來自環境變數（或 `.env`），完整清單見 [`.env.example`](.env.example) 與 [`app/core/config.py`](app/core/config.py)。

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite+aiosqlite:///./dev.db` | PostgreSQL 請用 `postgresql+asyncpg://...` |
| `ENVIRONMENT` | `local` | `local` / `test` / `staging` / `production` |
| `LOG_LEVEL` | `INFO` | 日誌等級 |
| `LOG_JSON` | `true` | 是否輸出 JSON 日誌 |

## 測試與程式碼品質

```bash
make test       # pytest + 覆蓋率報告
make lint       # ruff check + ruff format --check
make typecheck  # mypy --strict
make check      # 以上全部（與 CI 相同）
```

測試設計重點：

- 每個測試都會建立**全新的 app 與 in-memory SQLite**，測試之間完全隔離，不需要清理邏輯。
- 透過 httpx `AsyncClient` + `ASGITransport` 直接呼叫 ASGI app，不需要啟動伺服器。
- 同時涵蓋正常流程與錯誤路徑：驗證失敗、404、409、405、500、資料庫斷線時的 `/health`、以及「兩個請求同時新增相同 URL」的競態情境。

CI（`.github/workflows/ci.yml`）會執行：

1. **lint**：ruff + mypy
2. **test**：在 Python 3.9 與 3.12 上跑 pytest
3. **migrations**：對真正的 PostgreSQL 執行 `upgrade → downgrade → upgrade`，並以 `alembic check` 確認 models 與 migrations 一致

## 如何新增一個資源

以新增「筆記（notes）」為例：

1. **Model**：在 `app/models/note.py` 定義 `Note(TimestampMixin, Base)`，並在 `app/models/__init__.py` 匯出（Alembic 才看得到）。
2. **Migration**：
   ```bash
   make revision m="create notes"
   ```
   檢查產生的檔案後執行 `make migrate`。
3. **Schemas**：在 `app/schemas/note.py` 定義 `NoteCreate`、`NoteUpdate`、`NoteRead`（`from_attributes=True`）。
4. **Repository**：在 `app/repositories/note.py` 實作查詢；**不要**在這裡 commit。
5. **Unit of Work**：在 `app/db/uow.py` 的 `__aenter__` 加上 `self.notes = NoteRepository(self.session)`。
6. **錯誤代碼**：在 `app/core/errors.py` 的 `ErrorCode` 加上 `NOTE_NOT_FOUND`，並建立 `NoteNotFoundError(NotFoundError)`。
7. **Service**：在 `app/services/note.py` 撰寫商業邏輯，呼叫 `await self.uow.commit()`。
8. **Routes**：在 `app/api/routes/notes.py` 建立 router，在 `app/api/deps.py` 加上 `get_note_service`，最後在 `app/api/router.py` 中 `include_router`。
9. **Tests**：在 `tests/test_notes.py` 補上正常與錯誤路徑的測試。

## 設計決策

**為什麼分成 routes / services / repositories？**
路由層只認識 HTTP，服務層只認識商業規則，repository 只認識 SQL。這樣商業邏輯可以在不啟動 HTTP 的情況下測試，更換資料庫或 API 形式（例如加上 gRPC、背景任務）時也只需要改動單一層。對於這個規模的專案，三層已經足夠，刻意不再加入更多抽象（例如 generic repository、DI container）。

**為什麼用 Unit of Work，而不是在 dependency 裡自動 commit？**
自動 commit 會讓「交易在哪裡結束」變得不明確，也很容易在回應已送出後才發現 commit 失敗。UoW 讓服務層**明確地**呼叫 `commit()`，沒有 commit 的變更在離開時一律 rollback，行為可預期。

**為什麼唯一性檢查要做兩次？**
服務層先查一次 URL 是否存在，以便回傳友善的錯誤；但在併發情境下這個檢查並不可靠，所以資料庫的 unique constraint 才是真正的保證。commit 時若遇到 `IntegrityError`，同樣轉換成 `BOOKMARK_ALREADY_EXISTS`（有測試模擬這個競態）。

**為什麼 middleware 用純 ASGI 實作？**
Starlette 的 `BaseHTTPMiddleware` 會包裝整個回應串流，對 streaming 回應、background tasks 與 contextvars 都有已知的邊角問題。純 ASGI middleware 程式碼多幾行，但沒有這些副作用，額外開銷也更小。

**為什麼時間欄位要用自訂的 `UTCDateTime`？**
SQLite 不保存時區資訊，PostgreSQL 會。自訂型別確保寫入前一律轉成 UTC、讀出後一律帶有 UTC 時區，並直接拒絕 naive datetime，讓 API 在不同資料庫上的輸出一致。

**為什麼 tags 用 `lazy="selectin"`？**
在 asyncio 下，lazy loading 會直接拋出例外。`selectin` 以一次額外的 `IN` 查詢載入所有書籤的標籤，避免 N+1 查詢，也不需要在每個查詢手動加上 `options(...)`。

**為什麼用 `create_app()` 工廠，而不是模組層級的 `app`？**
匯入模組時不會產生副作用（讀取設定、建立連線），測試可以傳入自己的 `Settings` 建立獨立的 app。啟動時使用 `uvicorn app.main:create_app --factory`。

**為什麼支援 Python 3.9？**
許多既有環境仍停留在 3.9，因此程式碼刻意使用 `Optional[...]` / `Union[...]` 而不是 `X | Y`（Pydantic 與 FastAPI 會在執行期解析型別註解）。CI 同時在 3.9 與 3.12 上測試；Docker 映像則使用 3.12。

## 授權

[MIT](LICENSE) © 2026 lunacymoon
