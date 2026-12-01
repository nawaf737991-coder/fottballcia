"""Offline, dependency-free guards for the manual navy cover workflow.

These tests inspect source and check Bash syntax only. They never invoke Git,
Blogger, a browser, Actions, package installers, or any network operation.
"""
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/navy-backfill.yml'


def top_block(text, key):
    match = re.search(r'^' + re.escape(key) + r':\n(.*?)(?=^\S|\Z)', text, re.M | re.S)
    if not match:
        raise AssertionError(f'Missing top-level block: {key}')
    return match.group(1)


def workflow_steps(text):
    """Read only this file's fixed step indentation, without needing PyYAML."""
    starts = list(re.finditer(r'^      - name: (.+)$', text, re.M))
    return [
        (match.group(1), text[match.start():starts[i + 1].start()
         if i + 1 < len(starts) else len(text)])
        for i, match in enumerate(starts)
    ]


def step_run(block):
    lines = block.splitlines()
    for index, line in enumerate(lines):
        if line.startswith('        run: '):
            value = line[len('        run: '):]
            if value != '|':
                return value
            body = []
            for following in lines[index + 1:]:
                if not following.strip():
                    body.append('')
                elif following.startswith('          '):
                    body.append(following[10:])
                else:
                    break
            return '\n'.join(body).rstrip() + '\n'
    return ''


class NavyBackfillWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding='utf-8')
        cls.steps = workflow_steps(cls.text)

    def one_step(self, containing):
        matches = [(i, name, block) for i, (name, block) in enumerate(self.steps)
                   if containing in name]
        self.assertEqual(len(matches), 1, containing)
        return matches[0]

    def command_steps(self, command):
        return [(i, name, block) for i, (name, block) in enumerate(self.steps)
                if step_run(block) == command]

    def test_manual_dispatch_is_the_only_trigger(self):
        trigger = top_block(self.text, 'on')
        self.assertEqual(re.findall(r'^  ([\w-]+):', trigger, re.M),
                         ['workflow_dispatch'])
        self.assertNotRegex(self.text, r'(?m)^\s*(schedule|push|pull_request|workflow_run):')
        self.assertNotIn('cron:', self.text)

    def test_only_dry_and_limit_inputs_exist(self):
        trigger = top_block(self.text, 'on')
        self.assertEqual(re.findall(r'^      ([\w-]+):', trigger, re.M),
                         ['dry', 'limit'])
        dry, limit = trigger.split('      limit:', 1)
        self.assertIn('        default: "1"', dry)
        self.assertIn('        type: choice', dry)
        self.assertIn('        required: true', dry)
        self.assertEqual(re.findall(r'^          - "([^"]+)"$', dry, re.M), ['1', '0'])
        self.assertIn('        default: "0"', limit)
        self.assertIn('        type: string', limit)
        self.assertIn('        required: true', limit)

    def test_permissions_are_contents_write_only(self):
        self.assertEqual(top_block(self.text, 'permissions').strip(), 'contents: write')
        self.assertEqual(len(re.findall(r'^permissions:', self.text, re.M)), 1)
        self.assertNotRegex(self.text, r'(?m)^ +permissions:')

    def test_uses_the_seo_lock_without_cancelling_in_progress(self):
        concurrency = top_block(self.text, 'concurrency')
        self.assertIn('  group: seo-posts', concurrency)
        self.assertIn('  cancel-in-progress: false', concurrency)
        self.assertNotIn('${{', concurrency)
        self.assertIn('    timeout-minutes: 90', self.text)
        self.assertEqual(len(re.findall(r'^  [\w-]+:', top_block(self.text, 'jobs'), re.M)), 1)

    def test_only_blogger_and_google_oauth_secrets_are_referenced(self):
        secrets = re.findall(r'\$\{\{\s*secrets\.([A-Z_]+)\s*\}\}', self.text)
        expected = {'BLOGGER_BLOG_ID', 'GOOGLE_CLIENT_ID',
                    'GOOGLE_CLIENT_SECRET', 'GOOGLE_REFRESH_TOKEN'}
        self.assertEqual(set(secrets), expected)
        self.assertEqual(len(secrets), len(expected))
        for secret in expected:
            self.assertIn(f'      {secret}: ${{{{ secrets.{secret} }}}}', self.text)
        self.assertNotRegex(self.text, r'(?i)anthropic|gemini|openai|api_football|tiktok')

    def test_inputs_are_mapped_through_environment_not_shell_interpolation(self):
        self.assertIn('      DRY_RUN: ${{ inputs.dry }}', self.text)
        self.assertIn('      LIMIT: ${{ inputs.limit }}', self.text)
        self.assertIn('      PYTHONDONTWRITEBYTECODE: "1"', self.text)
        for name, block in self.steps:
            with self.subTest(step=name):
                self.assertNotIn('${{', step_run(block))

    def test_artifact_directory_exists_even_if_setup_or_validation_fails(self):
        index, _, block = self.one_step('Initialize run artifacts')
        self.assertEqual(index, 0)
        body = step_run(block)
        self.assertIn('mkdir -p /tmp/navy-backfill', body)
        self.assertIn('> /tmp/navy-backfill/workflow-context.txt', body)
        self.assertLess(body.index('mkdir -p'), body.index('[[ "$DRY_RUN"'))
        self.assertIn('[[ "$DRY_RUN" == \'1\' || "$DRY_RUN" == \'0\' ]]', body)
        self.assertIn('[[ "$LIMIT" =~ ^[0-9]+$ ]]', body)

    def test_checkout_targets_main_so_resets_keep_committed_scripts(self):
        _, _, block = self.one_step('Check out committed main scripts')
        self.assertIn('uses: actions/checkout@v4', block)
        self.assertIn('          ref: main', block)
        self.assertIn('          fetch-depth: 0', block)

    def test_python_runtime_parser_and_offline_tests_precede_plan(self):
        setup, _, setup_block = self.one_step('Set up Python')
        runtime, _, runtime_block = self.one_step('Install cover runtime')
        parser, _, parser_block = self.one_step('Install HTML parser')
        tests, _, tests_block = self.one_step('Run offline unit tests')
        plan, _, _ = self.one_step('Plan and take full live backup')
        self.assertIn('uses: actions/setup-python@v5', setup_block)
        self.assertIn('python-version: "3.12"', setup_block)
        self.assertEqual(step_run(runtime_block), 'bash tools/install_cover_runtime.sh')
        self.assertEqual(step_run(parser_block), 'python3 -m pip install -q beautifulsoup4')
        self.assertEqual(step_run(tests_block),
                         "PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_*.py'")
        self.assertLess(setup, runtime)
        self.assertLess(runtime, parser)
        self.assertLess(parser, tests)
        self.assertLess(tests, plan)

    def test_plan_uses_live_read_only_backup_interface_and_priority_post(self):
        _, _, block = self.one_step('Plan and take full live backup')
        self.assertEqual(step_run(block),
                         'python3 -u navy_backfill.py plan --out /tmp/navy-backfill '
                         '--limit "${LIMIT}" --priority 875953558999640789')
        self.assertNotIn('        if:', block)

    def test_before_artifact_is_immediately_after_plan_and_before_render(self):
        plan, _, _ = self.one_step('Plan and take full live backup')
        backup, _, block = self.one_step('Upload before-backup before any mutation')
        render, _, _ = self.one_step('Render approved navy-v1 covers')
        self.assertEqual(backup, plan + 1)
        self.assertEqual(render, backup + 1)
        self.assertIn('uses: actions/upload-artifact@v4', block)
        self.assertIn('name: navy-backfill-before-${{ github.run_id }}', block)
        self.assertIn('path: /tmp/navy-backfill', block)
        self.assertIn('retention-days: 30', block)
        self.assertIn('if-no-files-found: error', block)
        self.assertNotIn('        if:', block)

    def test_mutations_and_live_verifications_are_success_and_non_dry_gated(self):
        first, _, _ = self.one_step('Render approved navy-v1 covers')
        last, _, _ = self.one_step('Verify final API state')
        self.assertEqual(last - first + 1, 7)
        for name, block in self.steps[first:last + 1]:
            with self.subTest(step=name):
                self.assertIn("        if: success() && inputs.dry != '1'", block)
                self.assertNotIn('always()', block)
                self.assertNotIn('continue-on-error', block)

    def test_render_push_assets_canary_and_final_order_is_fixed(self):
        names = [name for name, _ in self.steps]
        expected = [
            'Render approved navy-v1 covers',
            'Push only generated cover JPEGs before changing posts',
            'Verify remote assets are ready with matching hashes',
            'Apply canary to at most three old posts',
            'Verify canary through API and public pages',
            'Apply remaining planned cover replacements',
            'Verify final API state and public pages',
            'Always retain full run backup, journal and summary',
        ]
        self.assertEqual(names[-len(expected):], expected)

    def test_exact_cli_interfaces_and_no_other_migration_commands(self):
        base = 'python3 -u navy_backfill.py '
        out = ' --out /tmp/navy-backfill'
        commands = [step_run(block) for _, block in self.steps
                    if step_run(block).startswith(base)]
        self.assertEqual(commands, [
            base + 'plan' + out + ' --limit "${LIMIT}" --priority 875953558999640789',
            base + 'render' + out + ' --workers 3',
            base + 'wait-assets' + out + ' --timeout 900',
            base + 'apply' + out + ' --max 3',
            base + 'verify' + out + ' --public',
            base + 'apply' + out,
            base + 'verify' + out + ' --public',
        ])

    def test_commit_stages_only_single_level_jpegs(self):
        _, _, block = self.one_step('Push only generated cover JPEGs')
        body = step_run(block)
        self.assertEqual(re.findall(r'^git add.*$', body, re.M), [])
        self.assertEqual(re.findall(r'^\s+git add.*$', body, re.M),
                         ['  git add -- img/navy-backfill-v1/*.jpg'])
        self.assertIn("done < <(git diff --cached --name-only -z)", body)
        self.assertIn('^img/navy-backfill-v1/[^/]+\\.jpg$', body)
        self.assertIn('[[ -f "$image" && ! -L "$image" ]]', body)
        self.assertNotRegex(body, r'git add\s+(?:-A|--all|\.|img(?:\s|$))')
        self.assertNotRegex(body, r'git commit[^\n]*(?:--all|\s-am?\s)')

    def test_retry_source_is_only_generated_images_and_outside_worktree(self):
        _, _, block = self.one_step('Push only generated cover JPEGs')
        body = step_run(block)
        self.assertIn('images=(img/navy-backfill-v1/*.jpg)', body)
        source = 'image_source="$(mktemp -d /tmp/navy-backfill-image-source.XXXXXX)"'
        self.assertIn(source, body)
        self.assertIn('cp -- "$image" "$image_source/"', body)
        self.assertLess(body.index(source), body.index('git reset'))
        self.assertLess(body.index('cp -- "$image"'), body.index('git reset'))
        copies = re.findall(r'^\s*cp .*$', body, re.M)
        self.assertEqual([line.strip() for line in copies], [
            'cp -- "$image" "$image_source/"',
            'cp -- "$image_source"/*.jpg img/navy-backfill-v1/',
        ])
        self.assertNotRegex(body, r'\bcp\s+-(?:r|a|R)')
        self.assertNotIn('/tmp/new', body)

    def test_push_has_four_fetch_reset_reapply_retries_and_bot_identity(self):
        _, _, block = self.one_step('Push only generated cover JPEGs')
        body = step_run(block)
        self.assertIn('git config user.name "fottballcia-bot"', body)
        self.assertIn('git config user.email "bot@users.noreply.github.com"', body)
        self.assertIn('for attempt in 1 2 3 4; do', body)
        ordered = ['for attempt in 1 2 3 4; do', 'git fetch -q origin main',
                   'git reset -q --hard origin/main',
                   'cp -- "$image_source"/*.jpg img/navy-backfill-v1/',
                   'git add -- img/navy-backfill-v1/*.jpg',
                   'git commit -q', 'git push -q origin HEAD:main']
        self.assertEqual([body.index(item) for item in ordered],
                         sorted(body.index(item) for item in ordered))
        self.assertTrue(body.rstrip().endswith('exit 1'))
        self.assertNotRegex(body, r'--force(?:-with-lease)?|\bgit push\b[^\n]*\s-f\b')

    def test_no_commands_modify_unapproved_paths_or_post_publication_state(self):
        commands = '\n'.join(step_run(block) for _, block in self.steps)
        self.assertNotRegex(commands, r'(?i)\b(?:publish|revert|delete|unpublish)\b')
        self.assertNotRegex(commands, r'\b(?:seo_poster|photo_backfill|tiktok|site_bot)\.py\b')
        self.assertNotRegex(commands, r'\bgit (?:clean|merge|rebase|pull|restore)\b')
        self.assertNotRegex(commands, r'\bgit add\b[^\n]*(?:\.py|__pycache__|\.html|\.json|themes|logo|data/)')
        self.assertNotIn('continue-on-error:', self.text)
        self.assertNotIn('|| true', commands)

    def test_full_run_artifact_is_always_retained_as_last_step(self):
        index, _, block = self.one_step('Always retain full run backup')
        self.assertEqual(index, len(self.steps) - 1)
        self.assertIn('        if: always()', block)
        self.assertIn('uses: actions/upload-artifact@v4', block)
        self.assertIn('name: navy-backfill-run-${{ github.run_id }}', block)
        self.assertIn('path: /tmp/navy-backfill', block)
        self.assertIn('retention-days: 30', block)
        self.assertIn('if-no-files-found: error', block)
        self.assertEqual(self.text.count('uses: actions/upload-artifact@v4'), 2)

    @unittest.skipUnless(shutil.which('bash'), 'Bash is unavailable')
    def test_all_run_scripts_have_valid_bash_syntax_without_executing_them(self):
        for name, block in self.steps:
            body = step_run(block)
            if not body:
                continue
            with self.subTest(step=name):
                result = subprocess.run(['bash', '-n'], input=body, text=True,
                                        capture_output=True, check=False, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
