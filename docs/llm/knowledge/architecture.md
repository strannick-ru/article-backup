# Архитектура, API платформ и инварианты кода

Скрипт локального бэкапа статей с Sponsr.ru и Boosty.to: конвертация в Markdown, скачивание медиа, инкрементальная синхронизация.

## 1. Структура модулей

```text
backup.py          -> CLI-точка входа, парсинг аргументов, preflight, генерация site/hugo.toml
src/
├── config.py      -> загрузка YAML-конфига; dataclasses Config, Source, Auth, HugoConfig, SyncConfig
├── database.py    -> SQLite-индекс, CRUD для PostRecord, таблица sync_state
├── downloader.py  -> BaseDownloader (ABC), Post, retry_request(), общая логика сохранения
├── sponsr.py      -> SponsorDownloader, API sponsr.ru
├── boosty.py      -> BoostyDownloader, API boosty.to
└── utils.py       -> транслитерация, фильтрация assets, парсинг URL
```

## 2. Ключевые классы и механизмы

- **`BaseDownloader`** (абстрактный базовый класс):
  - `sync()` — полная или инкрементальная синхронизация автора;
  - `fetch_posts_list()` — получение списка постов (с поддержкой инкрементального режима);
  - `download_single()` — скачивание одного поста по ID;
  - `_save_post()` — сохранение на диск + запись в БД;
  - `_download_assets()` — параллельное скачивание медиа (`ThreadPoolExecutor`, `MAX_WORKERS=5`) с retry;
  - `_deduplicate_filename()` — генерация уникального имени файла с хешем URL при коллизии.
- **`Post`** — dataclass: `post_id`, `title`, `content_html`, `post_date`, `source_url`, `tags`, `assets`.
- **`Database`** — SQLite wrapper: один connection на сессию, `timeout=30`, WAL mode (защита от `database is locked` при нескольких источниках), context manager (`with Database(...) as db:`), таблица `sync_state` (`platform`, `author`, `is_full_sync`, `last_sync_at`).
- **`retry_request()`** (`src/downloader.py`): не ретраит 4xx кроме `429 Too Many Requests`.
  - Для API-запросов: по умолчанию `max_retries=3`, exponential backoff (`base_delay=1.0`, `max_delay=30.0`, `backoff_factor=2.0`).
  - Для скачивания assets (`_download_assets()`): повторяет весь цикл `GET` + streaming + запись файла до 10 попыток с задержками `[3, 5, 7, 10, 15, 15, 15, 15, 15]` секунд и удаляет partial-файл после сбоя.
- **Preflight и `sync.on_error`:** перед полной синхронизацией `backup.py` проверяет авторизацию всех источников. `stop` (по умолчанию) останавливает запуск до скачивания; `continue` пропускает проблемные источники.

## 3. API платформ

- **Sponsr (`src/sponsr.py`):**
  - Список постов: `GET /project/{project_id}/more-posts/?offset={n}` (`project_id` берётся из `__NEXT_DATA__` на странице проекта).
  - Один пост: парсинг `__NEXT_DATA__` со страницы `/{author}/{post_id}/`.
  - Авторизация: заголовок `Cookie`.
- **Boosty (`src/boosty.py`):**
  - Список постов: `GET /v1/blog/{author}/post/?limit=20&offset={token}`.
  - Один пост: `GET /v1/blog/{author}/post/{uuid}`.
  - Авторизация: `Cookie` + `Authorization: Bearer`.

## 4. Инварианты и особенности

### Общие, Markdown, ссылки и assets
1. Заголовки могут содержать кавычки — экранируются для YAML. Заголовок выводится Hugo из frontmatter (`title`), поэтому конвертеры платформ не добавляют `# Заголовок` в body Markdown.
2. Внутренние ссылки между статьями исправляются после скачивания всех постов однопроходным `replace_internal_links()` (`src/utils.py`, поддерживает экранированные `\(` `\)` и сбалансированные `(...)` скобки в URL); frontmatter при этом не модифицируется; исправление ограничено одной платформой и одним автором. При генерации Markdown (Sponsr и Boosty) скобки `(` и `)` в URL кодируются в `%28`/`%29` через `encode_markdown_url()`.
3. Дедупликация имён скачиваемых assets (добавление 8-символьного MD5-хеша URL) выполняется *до* записи файла и потокобезопасна, иначе Markdown может ссылаться на несуществующий файл.
4. Assets с `force=True` скачиваются в обход фильтра `asset_types` (используется для превью видео).
5. Инкрементальная синхронизация: после первой полной загрузки (`is_full_sync=True`) посты идут чанками по 20 от новых к старым (`offset=0` — самые свежие); остановка происходит после `safety_chunks + 1` чистых чанков подряд (по умолчанию `safety_chunks=1`: первый чистый + 1 защитный).

### Sponsr
6. Перед `html2text` HTML предобрабатывается: слияние вложенных `<em><em>` и соседних `<em>`/`<i>` (включая `<b><em>` и `<a><em>` при обходе снизу вверх) в одном родителе; для сохранения пробелов вокруг inline-тегов (`<b>`, `<em>`, `<a>`) вставляется маркер `@@@SP@@@`, который заменяется на пробел после конвертации (для прямой кавычки `"` пробел добавляется только с внешней стороны).
7. Встроенные видео (`iframe`/`embed`) конвертируются в чистую Markdown-ссылку `[📹 Видео](embed_url)`; рендеринг `<iframe>` выполняет Hugo render hook (см. `ops-release.md`).
8. Теги в API могут приходить как массив строк (старый формат) или как объекты `{tag: {tag_name: "..."}}` — извлекается только `tag_name`.
9. В `sync()` новые посты догружаются полным запросом по `post_id` (`FETCH_FULL_POST_IN_SYNC`, как в `download_single()`), так как HTML из `/more-posts` отличается от HTML страницы поста.

### Boosty
10. URL картинок не содержат расширения — расширение определяется по `Content-Type`.
11. Контент приходит массивом блоков: `BLOCK_END` разделяет параграфы, inline-блоки (`text`, `link`) между двумя `BLOCK_END` склеиваются в один параграф; позиции стилей глобальны относительно начала параграфа и нормализуются вычитанием offset предыдущих блоков.
12. При применении стилей (`bold`/`italic`) пробелы на границах выносятся наружу маркеров (`*текст *` → `*текст* `), фрагменты из одних пробелов не оборачиваются.
13. Блоки `ok_video`: из `playerUrls` (временные подписанные URL) выбирается лучшее качество (`full_hd > ... > lowest`, fallback `hls`/`dash`) и скачивается как asset. Превью (`preview`/`previewUrl`) скачивается всегда (`force=True`). Если превью есть — `[![📹 Видео](assets/preview.jpg)](video_link)`, иначе `[📹 Видео](video_link)`. Приоритет `video_link`: локальный видеофайл > `ok.ru/video/{vid}` > `ok.ru/videoembed/{id}`.
14. Блоки `file` скачиваются как assets и выводятся в Markdown ссылками на локальные файлы. Для `audio_file` и `file` к URL подмешивается `signedQuery` ответа поста через `_sign_media_url()` без перезаписи уже имеющихся query-параметров.

## 5. Соглашения и типовые задачи по коду

- **Slug папки поста:** `{YYYY-MM-DD}-{transliterated-title}-{short-hash}` (старые посты без хеша сохраняют обратную совместимость).
- **Assets:** лежат в подпапке `assets/` рядом с `index.md`.
- **Белый список расширений:** `jpg, png, gif, webp, svg, mp4, webm, mov, mkv, avi, mp3, wav, flac, ogg, pdf`.
- **Добавить платформу:** создать `src/<platform>.py` с подклассом `BaseDownloader` (`_setup_session`, `fetch_posts_list`, `fetch_post`, `_parse_post`, `_to_markdown`), зарегистрировать в `backup.py: get_downloader()`, добавить auth-поля в `src/config.py`.
- **Изменить frontmatter:** `BaseDownloader._make_frontmatter()`.
- **Изменить фильтрацию assets:** `src/utils.py` (`ASSET_TYPES`, `should_download_asset()`) и `src/config.py` (`Source.asset_types`: `image`, `video`, `audio`, `document`).
- **Настроить retry:** `src/downloader.py` (`retry_request()` и вызов в `_download_assets()`).
- **Настроить инкрементальную синхронизацию:** `src/downloader.py: sync()` (`safety_chunks`), `src/sponsr.py` и `src/boosty.py: fetch_posts_list()`, `src/database.py` (`sync_state`).
