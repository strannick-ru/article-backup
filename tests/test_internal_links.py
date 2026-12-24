import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.boosty import BoostyDownloader
from src.config import Auth, Config, Source
from src.database import Database, PostRecord
from src.downloader import Post
from src.sponsr import SponsorDownloader
from src.utils import extract_internal_links


class InternalLinksTests(unittest.TestCase):
    def test_extract_sponsr_link_with_escaped_parens(self):
        """URL с экранированными скобками \\( ... \\) извлекается целиком без закрывающей скобки ссылки."""
        url = (
            r"https://sponsr.ru/marahovsky/191900/Povelitel_fakapov/"
            r"#:~:text=сценарию%20\(или%20образом\)%2C%20нами%20перипетия"
        )
        md = f'[_Лихих Перипетий_]({url})'

        links = extract_internal_links(md)

        self.assertEqual(len(links), 1)
        self.assertEqual(links[0], (url, 'sponsr', 'marahovsky', '191900'))

    def test_extract_sponsr_link_with_balanced_parens(self):
        """URL со сбалансированными скобками извлекается целиком, не захватывая внешнюю )."""
        url = (
            "https://sponsr.ru/marahovsky/191900/Povelitel_fakapov/"
            "#:~:text=сценарию%20(или%20образом)%2C%20нами"
        )
        md = f'[текст]({url}) и (см. https://sponsr.ru/marahovsky/191552/slug_(1))'

        links = extract_internal_links(md)

        self.assertEqual(
            links,
            [
                (url, 'sponsr', 'marahovsky', '191900'),
                ('https://sponsr.ru/marahovsky/191552/slug_(1)', 'sponsr', 'marahovsky', '191552'),
            ],
        )

    def test_extract_boosty_link_with_parens(self):
        """Boosty URL со скобками (экранированными и сбалансированными) извлекается целиком."""
        url_escaped = r"https://boosty.to/author/posts/abc-123#:~:text=a\(b\)c"
        url_balanced = "https://boosty.to/author/posts/def-456#:~:text=a(b)c"
        md = f'[один]({url_escaped}) и [два]({url_balanced})'

        links = extract_internal_links(md)

        self.assertEqual(
            links,
            [
                (url_escaped, 'boosty', 'author', 'abc-123'),
                (url_balanced, 'boosty', 'author', 'def-456'),
            ],
        )

    def test_fix_internal_links_handles_parens_and_prefix_urls(self):
        """fix_internal_links полностью заменяет URL со скобками и не ломает длинный URL при наличии короткого."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "index.db"
            post_dir = root / "sponsr" / "marahovsky" / "posts" / "2026-12-12-main-200026"
            post_dir.mkdir(parents=True)

            long_with_parens = (
                r"https://sponsr.ru/marahovsky/191900/Povelitel_fakapov/"
                r"#:~:text=сценарию%20\(или%20образом\)%2C%20нами"
            )
            short_191552 = "https://sponsr.ru/marahovsky/191552/"
            long_191552 = "https://sponsr.ru/marahovsky/191552/Gomer_u_podezda/#:~:text=миф"

            md_path = post_dir / "index.md"
            md_path.write_text(
                "---\n"
                "title: Test\n"
                "source: https://sponsr.ru/marahovsky/200026/\n"
                "---\n\n"
                f'[короткая]({short_191552}) и [длинная]({long_191552}) и [скобки]({long_with_parens})\n',
                encoding='utf-8',
            )

            with Database(db_path) as db:
                db.add_post(PostRecord(
                    platform='sponsr', author='marahovsky', post_id='200026',
                    title='Main', slug='2026-12-12-main-200026',
                    post_date='2026-12-12', source_url='https://sponsr.ru/marahovsky/200026/',
                    local_path=str(post_dir), tags='[]', synced_at='2026-12-12',
                ))
                db.add_post(PostRecord(
                    platform='sponsr', author='marahovsky', post_id='191552',
                    title='Gomer', slug='2026-11-01-gomer-191552',
                    post_date='2026-11-01', source_url=short_191552,
                    local_path=str(root / 'p1'), tags='[]', synced_at='2026-11-01',
                ))
                db.add_post(PostRecord(
                    platform='sponsr', author='marahovsky', post_id='191900',
                    title='Povelitel', slug='2026-11-03-povelitel-191900',
                    post_date='2026-11-03', source_url='https://sponsr.ru/marahovsky/191900/',
                    local_path=str(root / 'p2'), tags='[]', synced_at='2026-11-03',
                ))

                cfg = Config(output_dir=root, auth=Auth())
                src = Source(platform='sponsr', author='marahovsky')
                with patch('src.sponsr.load_cookie', return_value='fake'):
                    dl = SponsorDownloader(cfg, src, db)

                dl.fix_internal_links()

            result = md_path.read_text(encoding='utf-8')
            self.assertIn('source: https://sponsr.ru/marahovsky/200026/', result)
            self.assertIn(
                '[короткая](../2026-11-01-gomer-191552/) '
                'и [длинная](../2026-11-01-gomer-191552/) '
                'и [скобки](../2026-11-03-povelitel-191900/)',
                result,
            )
            self.assertNotIn('%2C%20нами', result)
            self.assertNotIn('Gomer_u_podezda', result)

    def test_boosty_link_encodes_parens_in_url(self):
        """Boosty кодирует скобки в URL при генерации Markdown-ссылки."""
        cfg = Config(output_dir=Path('/tmp/test'), auth=Auth())
        src = Source(platform='boosty', author='test_author')
        with patch('src.boosty.load_cookie', return_value='fake'), \
             patch('src.boosty.load_auth_header', return_value='Bearer fake'):
            dl = BoostyDownloader(cfg, src, None)

        blocks = [
            {
                'type': 'link',
                'url': 'https://ru.wikipedia.org/wiki/Кот_(значения)',
                'content': json.dumps(['Кот', 'unstyled', []]),
            },
            {'type': 'text', 'modificator': 'BLOCK_END', 'content': ''},
        ]
        post = Post(
            post_id='1', title='T', content_html=json.dumps(blocks),
            post_date='2025-01-01', source_url='u', tags=[], assets=[],
        )

        md = dl._to_markdown(post, {})
        self.assertEqual(md.strip(), '[Кот](https://ru.wikipedia.org/wiki/Кот_%28значения%29)')


if __name__ == '__main__':
    unittest.main()
