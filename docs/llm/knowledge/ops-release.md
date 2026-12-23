# Эксплуатация (Docker, Hugo, CI) и Release Playbook

## 1. Docker и публикация образов

```text
Dockerfile              -> Python 3.12-slim, копирует backup.py и src/
docker-compose.yml      -> готовый образ из GHCR (для пользователей)
docker-compose-dev.yml  -> сборка из исходников (build: .) для разработки
run-docker.sh           -> обёртка запуска с учётом output_dir из config.yaml и дедупликацией на хосте
.dockerignore           -> исключает __pycache__, .git, backup/, site/public/ и др.
```

- Штатный запуск: `./run-docker.sh` (или `./run-docker.sh hugo`, `build`, `shell`). Использует `docker-compose.yml`.
- Разработка:
  ```bash
  docker compose -f docker-compose-dev.yml build
  docker compose -f docker-compose-dev.yml run --rm backup
  ```
- При `sync.on_error: continue` Docker-запуск пропускает проблемные источники и собирает Hugo-сайт из доступных данных.
- **GHCR CI:** workflow `.github/workflows/docker-publish.yml` по тегу `v*` собирает мультиплатформенный образ (`amd64`/`arm64`) и публикует `ghcr.io/strannick-ru/article-backup:latest` и `:vX.Y.Z`.

## 2. Hugo-сайт и инварианты сборки

```text
site/
├── hugo.toml           -> конфиг Hugo (перезаписывается при каждом запуске backup.py)
├── build.sh            -> локальная сборка + копирование CSS + дедупликация assets
├── deduplicate-assets.sh -> замена идентичных public-копий assets на hardlinks к бэкапу
├── static/css/         -> стили (reader.css; темы Light, Dark, Sepia, Gruvbox, Everforest)
├── layouts/_default/   -> baseof.html, single.html, list.html, rss.xml, _markup/render-link.html
└── public/             -> сгенерированный сайт (очищается перед каждой сборкой)
```

- **Конфигурация `site/hugo.toml`:** генерируется `backup.py: generate_hugo_config()` из секции `hugo:` (`base_url`, `title`, `language_code`, `default_theme`). Ручные правки не сохраняются. Задаёт `locale`, `defaultContentLanguage` и `[languages.<lang>].locale` (без устаревшего `languageCode`).
- **Симлинк `site/content` vs `[[module.mounts]]`:** Hugo (проверено на v0.166.0) не заходит в `content`, если это симлинк за пределы корня проекта, и молча собирает пустой сайт.
  - В **Docker** `run-docker.sh` удаляет симлинк `site/content` и создаёт обычный каталог-точку монтирования бэкапа; при заданном `BACKUP_OUTPUT_DIR` `backup.py` не пишет `[[module.mounts]]`.
  - Для **локальной сборки** `backup.py` добавляет в `hugo.toml` секцию `[[module.mounts]]` с относительным путём до `output_dir`. Симлинк `site/content` остаётся для `site/build.sh` (передаёт `content` в дедупликацию); Hugo его игнорирует, дублей страниц нет.
- **Копирование CSS и код возврата:** после `hugo --minify` (и в compose, и в `site/build.sh`) `public/css` копируется в папки авторов для автономной раздачи через субдомены. Compose-цикл не должен падать при отсутствии каталога одной из платформ, иначе `set -e` в `run-docker.sh` оборвёт выполнение до дедупликации.
- **Hardlink-дедупликация (`site/deduplicate-assets.sh`):** после успешной сборки заменяет идентичные файлы `assets` в `site/public` на hardlinks к исходникам бэкапа. Перед каждой сборкой выполняется `rm -rf public`, чтобы Hugo не перезаписал hardlinked-файлы бэкапа. В Docker дедупликация идёт на хосте из `run-docker.sh`; при разных ФС остаются обычные копии.
- **URL, субдомены, видео и RSS:**
  - Включён `relativeURLs = true`; CSS и внешние ресурсы используют `relURL`.
  - В `list.html` ссылки на посты **обязаны** использовать `path.Base .RelPermalink` (связка `relativeURLs + relURL` даёт `../../../path/` и 404 при субдоменной раздаче автора).
  - `site/layouts/_default/_markup/render-link.html` распознаёт embed URL видеохостингов (Rutube, YouTube, Vimeo, OK.ru, VK) и рендерит `<iframe>` внутри `.video-container`.
  - Кастомный CSS автора: `backup/{platform}/{author}/css/author.css` с переопределением CSS-переменных.
  - RSS генерируется для `/{platform}/{author}/index.xml` и `/{platform}/{author}/posts/index.xml` (`title` из `author`, `description` из `display_name` в `posts/_index.md`).

### Типичные правки Hugo и Docker
- **Шаблоны Hugo:** `site/layouts/_default/` (`single.html`, `list.html`, `baseof.html`, `rss.xml`, `_markup/render-link.html`).
- **Настройки Hugo:** `config.yaml` (`hugo:`), `src/config.py: HugoConfig`, `backup.py: generate_hugo_config()`.
- **Docker:** `Dockerfile`, `docker-compose.yml`, `docker-compose-dev.yml`, `run-docker.sh`.

## 3. Release Playbook

**Упаковка PyPI (`pyproject.toml`):** `backup.py` (`py-modules`), `src/` (`packages.find`), entry point `article-backup = backup:main`.

1. **Обновить версию и changelog:**
   - `pyproject.toml`: `version = "X.Y.Z"`
   - `CHANGELOG.md`: перенести `[Unreleased]` → `[X.Y.Z]` с датой.
2. **Проверить `README.md`:** актуальность инструкций и бейджи PyPI, Python, License.
3. **Собрать и проверить пакет:**
   ```bash
   rm -rf dist article_backup.egg-info
   python -m build
   python -m twine check dist/*
   ```
4. **Опубликовать на PyPI:**
   - Если `TWINE_PASSWORD` задан в окружении:
     ```bash
     TWINE_USERNAME="${TWINE_USERNAME:-__token__}" python -m twine upload dist/*
     ```
   - Если токен не задан — остановиться и попросить пользователя выполнить локально:
     ```bash
     TWINE_USERNAME=__token__ TWINE_PASSWORD='pypi-...' python -m twine upload dist/*
     ```
5. **Git-релиз** (предварительно согласовать сообщение коммита; русский язык, без emoji, явный `git add`):
   ```bash
   git add pyproject.toml CHANGELOG.md README.md
   git commit -m "Релиз vX.Y.Z: краткое описание"
   git tag -a vX.Y.Z -m "Релиз vX.Y.Z"
   git push origin main
   git push origin vX.Y.Z
   ```
6. **GitHub Release** (заголовок и описание из `CHANGELOG.md`, на русском и без emoji) + quickstart-архив:
   ```bash
   tar -czf article-backup-vX.Y.Z-quickstart.tar.gz \
     README.md LICENSE config.yaml.example \
     docker-compose.yml docker-compose-dev.yml \
     Dockerfile .dockerignore run-docker.sh \
     requirements.txt pyproject.toml \
     --transform 's,^,article-backup/,'
   gh release upload vX.Y.Z article-backup-vX.Y.Z-quickstart.tar.gz
   ```
7. **После релиза:** проверить `https://pypi.org/project/article-backup/`, установку `pip install article-backup==X.Y.Z`, GitHub Release с assets; удалить ненужные локальные generated artifacts (`dist/`, `*.egg-info/`, `article-backup-vX.Y.Z-quickstart.tar.gz`).
