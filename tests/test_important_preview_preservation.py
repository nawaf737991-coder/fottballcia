import ast
import hashlib
from pathlib import Path
import unittest

from test_theme_brand_name import prior_identity_baseline

ROOT = Path(__file__).resolve().parents[1]
# 4 Dec: owner authorized Qadisiyah alignment and additive important-preview dispatch.
# Also pin authorized Arabic club news filtering and daily coverage retention.
# Other legacy hashes, schedules, quotas and theme remain pinned.
EXPECTED = {'match_policy.py': '9c7465953f99c6a4a9fdf6b0f529a74d9135f99f63de9632fa79758ecd00efe8', 'previews.py': '703d43bd133f5278fd593adf0cf9d8d0eb2b9205199bdd6a5165a11280749d78', 'quality.py': '78bcaf83ac74f1428281e39c38fa6b2a23fec02dd603231cc1eb2b9b0fc97417', 'content_seo.py': '04bc969f24e23a87da57732da3aaa8a9ed8e66bc13bd2a4eadf2bfddb7f2cdae', 'themes/Footballcia_Theme.xml': 'be56e51e6eb337d65f4c29746162bc024f612e40f2829b9d8caaba207e14ed9a', '.github/workflows/seo.yml': '715b7c241f8400ab28cfbf92bfb42cb24fa66328bb385be2e958825ceebaadcf', '.github/workflows/site.yml': 'fb7a137ab5497dfa732bdcee7b2508b8f22f7086c8ea9491fd9051543d514eea', '.github/workflows/backfill.yml': 'a63ea0d65b28fadb1409d7383af22943daaeb1daff4dd2f7861f3d82844f678a', '.github/workflows/cleanup.yml': 'f841b1ca32e99c1b36bc191d7e77a3ca2c14f5b29167c67323a4ea0f520793ec', '.github/workflows/matches-page.yml': '1d61745d41db6a563b9dc82e781cde75066ec07aa43da635c8cd016db5571fae', '.github/workflows/photo-backfill.yml': '32c3dfd927fc0dac75cdf571cddd4ed354b6847427e661a4bbd4a3f8081b7b5d', '.github/workflows/previews.yml': '69a9d2f2c9d5737595a2996545a7f1a7a787c6357cbf6792a8a132cb7b762323', '.github/workflows/ticker.yml': 'c81954145a0aa2121293d524e17be24f3f37027dda3aa4dbcfbb2d9ded8825f9', '.github/workflows/mc-test.yml': '7365dee5f1ae0802141f4216e5d6a5a6fc836e7fc6b769939b151536846edea8', '.github/workflows/mkpage.yml': 'be2087a25590d3caa07e93b3e9131dbdcaa2bc94ccca7a5e48119f110a5dfd1a', '.github/workflows/add-tweet.yml': '68e29916a812679086b9a927632db3cd56f74cbbea87e5896fe5ce28f63d698e', '.github/workflows/yt-videos.yml': '8dde93d322a4f67a9fd6fe6c8246074a4cdca7b7ca641f24b72f326e22180a01', '.github/workflows/match-pages.yml': '0ab73b5447b98eb57f2128ce134758c4986be8abc430b19c8a4f79f83955295e', '.github/workflows/fix-schema.yml': '93d91b5025fe994422549d2c25e4641a417622a8aaa14d2dbdb6548244a1ab8e', '.github/workflows/admin-fix.yml': '97c5edeb2367ef9f11226dfc17f916fdd28bae4cd35fcee15a4fc954872b890b', '.github/workflows/navy-backfill.yml': '1bf14d0cdfceda92b390f161a60acaa77d150009762454ee45a0a21a1e0626ed', '.github/workflows/photo-first-restore.yml': 'bf4c208e145115920f0a536b47d1ca651d2555f6ce8c729ecf029b407ab04d36', '.github/workflows/photo-first-verify.yml': 'e86678c071b49c6c27453590391eca22ef6359aefc9847c8b8b6e3a83dc3a36f', '.github/workflows/gulf-content.yml': '9c3a79125cfe815f0e6ee93866604122f9b9e8cf44fd521e29f02d51b900cf0d', '.github/workflows/verified-article.yml': '686f60a91191a175ce7569ed0d503a0d151a4bccfaddb3046ba644f686f1424f'}

def prior_worker_policy_baseline(name, text):
    """Reverse reviewed draft/quota/suspension/ledger deltas, not whole regions."""
    replacements = []
    if name == 'themes/Footballcia_Theme.xml':
        return prior_identity_baseline(text)
    ledger_writers = {'.github/workflows/seo.yml', '.github/workflows/previews.yml',
                      '.github/workflows/match-pages.yml', '.github/workflows/gulf-content.yml'}
    if name in ledger_writers:
        ledger_steps = (
            '      - name: Preserve shared editorial ledger even after an uncertain insert\n'
            '        id: editorial_ledger\n'
            '        if: always()\n'
            '        run: bash tools/commit_editorial_ledger.sh\n'
            '      - name: Retain exact editorial ledger for recovery\n'
            '        if: always()\n'
            '        uses: actions/upload-artifact@v4\n'
            '        with:\n'
            '          name: editorial-ledger-${{ github.workflow }}-${{ github.run_id }}-${{ github.run_attempt }}\n'
            '          path: data/editorial_draft_ledger.json\n'
            '          if-no-files-found: ignore\n'
            '          retention-days: 90\n')
        for current, previous in [
                (ledger_steps, ''),
                ('      - uses: actions/checkout@v4\n        with:\n          ref: main\n', '      - uses: actions/checkout@v4\n'),
                ("if: always() && steps.editorial_ledger.outcome == 'success' && ", 'if: always() && ')]:
            if text.count(current) != 1:
                raise AssertionError('Reviewed ledger delta missing/duplicated in ' + name)
            text = text.replace(current, previous, 1)
    if name == 'previews.py':
        replacements = [('والنتيجة لحظة بلحظة على الصفحة الرئيسية لFootballcia.',
                         'والنتيجة لحظة بلحظة على الصفحة الرئيسية لعالم المستديرة.')]
    if name in ('.github/workflows/previews.yml', '.github/workflows/match-pages.yml'):
        replacements = [("      SEO_DRAFT: '1'\n", "      SEO_DRAFT: ${{ vars.SEO_DRAFT || '0' }}\n")]
    if name == '.github/workflows/previews.yml':
        replacements += [('  group: seo-posts\n', '  group: match-previews\n')]
        # 5 Dec owner requested result images; exact read-only images mode only.
        replacements += [(
            '      images_only:\n'
            '        description: "1 = تحديث صور نتائج التغريدات فقط دون مقالات أو فيديوهات"\n'
            '        default: "0"\n', ''),
            ("      SOCIAL_IMAGES_ONLY: ${{ inputs.images_only || '0' }}\n", ''),
            ("if: always() && inputs.dry != '1' && inputs.images_only != '1'\n",
             "if: always() && inputs.dry != '1'\n")]
    if name == '.github/workflows/match-pages.yml':
        replacements += [("      PAGES_MAX_DAY: '0'  # Legacy short match posts suspended by 3 Dec policy\n", "      PAGES_MAX_DAY: '5'\n"),
                         ("      PAGES_PER_RUN: '0'\n", "      PAGES_PER_RUN: '2'\n")]
    if name == '.github/workflows/matches-page.yml':
        replacements = [('        # Existing timetable Posts stay unchanged pending owner review.\n        if: ${{ false }}\n', '        if: always()\n')]
    if name == '.github/workflows/seo.yml':
        replacements = [
            ("      SEO_DRAFT: '1'  # Owner policy: drafts only, never transient LIVE\n", "      SEO_DRAFT: ${{ vars.SEO_DRAFT || '0' }}\n"),
            ("      MAX_REPORTS: '1'\n", "      MAX_REPORTS: '6'\n"),
            ("      # Standard drafts: 10/day Riyadh. Important previews/reports/news are quota-exempt.\n", ''),
            ("      DAILY_LIVE_TOTAL: '10'\n", "      DAILY_LIVE_TOTAL: '60'\n"),
            ("      DAILY_NEWS: '10'\n", "      DAILY_NEWS: '3'\n"),
            ("      DAILY_DRAFTS: '10'\n", "      DAILY_DRAFTS: '3'\n"),
            ("      MAX_NEWS: '1'\n", "      MAX_NEWS: '4'\n"),
            ('        run: pip install -q pillow arabic-reshaper python-bidi beautifulsoup4 requests\n',
             '        run: pip install -q pillow arabic-reshaper python-bidi\n'),
        ]
    for current, previous in replacements:
        if text.count(current) != 1:
            raise AssertionError('Reviewed worker policy delta missing/duplicated in ' + name + ': ' + current)
        text = text.replace(current, previous, 1)
    return text


class ImportantPreviewPreservation(unittest.TestCase):
    def test_existing_jobs_policy_theme_and_drafts_byte_preserved(self):
        for name, digest in EXPECTED.items():
            with self.subTest(name=name):
                source = prior_worker_policy_baseline(name, (ROOT / name).read_text()).encode()
                if name == '.github/workflows/verified-article.yml':
                    # Reviewed Dec-3 suspension: apply=False, read-only checkout,
                    # no state-write/push step; exact new file still byte-pinned.
                    # test_editorial_workflows independently checks these gates.
                    digest = '19fd56294f9036f9c8da535df5ca7c0a8a52c020b4e5041df58b7e914371e4af'
                if name == 'previews.py':
                    # 3 Dec 02:02: owner restored match/result cards above news.
                    # 4 Dec 01:43: owner requested repair of stalled SOCIAL sync.
                    # 4 Dec 02:10: owner restored two-team images for match tweets.
                    # Reviewed fixture bridge/result/lineup guards are now pinned;
                    # article publisher, disabled caps and theme remain unchanged.
                    text = source.decode()
                    renderer = next(n for n in ast.parse(text).body
                                    if isinstance(n, ast.FunctionDef) and n.name == 'tweets_page')
                    lines = text.splitlines(keepends=True)
                    source = (''.join(lines[:renderer.lineno - 1])
                              + '# MANUAL_SOCIAL_PAGE_RENDERER\n'
                              + ''.join(lines[renderer.end_lineno:])).encode()
                    # 5 Dec: images-only read-only branch skips articles/videos;
                    # exact remaining worker code is pinned, not broadly excluded.
                    digest = '2afa2ad27a647bb1493715c0792241ca29d0232eb4ea937ca0eae3c7c314ad91'
                self.assertEqual(hashlib.sha256(source).hexdigest(), digest)

    def test_separate_schedule_uses_same_publication_lock(self):
        text = (ROOT / '.github/workflows/important-previews.yml').read_text()
        self.assertIn('6,16,26,36,46,56 * * * *', text)
        self.assertIn('group: seo-posts', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertIn('workflow_dispatch:', text)
        self.assertNotIn('DAILY_LIVE_TOTAL', text)
        self.assertNotIn('DAILY_REPORTS', text)
        self.assertNotIn('PREVIEWS_ON', text)
        self.assertNotIn('seo_poster.py all', text)

    def test_image_commit_precedes_insertion_and_artifacts_always_saved(self):
        text = (ROOT / '.github/workflows/important-previews.yml').read_text()
        self.assertLess(text.index('important_previews.py prepare'), text.index('commit_important_previews.sh prepared'))
        self.assertLess(text.index('commit_important_previews.sh prepared'), text.index('important_previews.py apply'))
        self.assertIn('if: always()', text)
        self.assertIn('artifacts/important-previews/', text)

    def test_state_commit_is_scoped_never_git_add_all(self):
        text = (ROOT / 'tools/commit_important_previews.sh').read_text()
        self.assertIn('data/important_previews_state.json', text)
        self.assertNotIn('git add -A', text)
        self.assertNotIn('git push --force', text)
        self.assertNotIn('data/match_pages_state.json', text)
        self.assertNotIn('data/previews_state.json', text)

if __name__ == '__main__':
    unittest.main()
