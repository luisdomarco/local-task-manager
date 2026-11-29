"""The vault's guide for agents (tm/agentsmd.py): AGENTS.md written from the vault's own structure and projects, the
owner's text around it kept byte for byte, on and off from Settings (POST /api/vault/agents) and from tools/vault.py,
written again when what it says changes — and its commands work as written. On temp copies of the samples only.

The CLI it names is the vault's own shim; that, and how it resolves the app, is tests/test_vault_shim.py (SUP-407)."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import server
from tm import agentsmd, vaultsettings, vaultshim
from tm.store import Store, StoreError
from tm.structures.ticketing import rules
from tools import vault
from tools.serve_sample import copy_sample

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(APP_DIR, 'sample-vault')
LEGACY = os.path.join(APP_DIR, 'sample-vault-legacy')


class GuideBase(unittest.TestCase):
    sample, structure = SAMPLE, 'ticketing'

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='tm-agents-md-')
        self.root = copy_sample(self.sample, os.path.join(self.tmp, 'vault'))
        self.s = Store(self.root, None, self.structure, enforce_structure=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.root, name)

    def read(self, name):
        with open(self.path(name), encoding='utf-8') as f:
            return f.read()

    def write(self, name, text):
        with open(self.path(name), 'w', encoding='utf-8') as f:
            f.write(text)


class RenderTest(GuideBase):
    def test_it_names_every_type_project_and_relation_kind_from_the_structure(self):
        text = agentsmd.render(self.s.agents_info())
        for name, t in self.s.structure.types.items():
            self.assertIn(f'| `{name}` {t.label} |', text)
        for key in ('ACME', 'MOVE', 'OPS'):
            self.assertIn(f'| {key} |', text)
        self.assertIn('`blocked` in `depends_on`', text)
        self.assertIn('| STY-5 |', text, 'a real ref of the type, as the vault draws it')
        self.assertIn(f'python3 {vaultshim.REL} overview', text)
        self.assertTrue(text.startswith(agentsmd.START) and text.rstrip().endswith(agentsmd.END))

    def test_the_same_vault_gives_the_same_text_with_no_date_in_it(self):
        a = agentsmd.render(self.s.agents_info())
        self.assertEqual(a, agentsmd.render(self.s.agents_info()))
        self.assertIsNone(re.search(r'20\d\d-\d\d-\d\d', a))

    def test_who_work_is_handed_to_is_told_only_where_the_vault_has_it(self):
        """Responsible starts off in every vault: the guide says nothing about it until the owner turns it on."""
        self.assertNotIn('--set responsible=', agentsmd.render(self.s.agents_info()))
        self.s.save_vault_settings({'enabled_features': ['responsible']})
        text = agentsmd.render(self.s.agents_info())
        self.assertIn('--set responsible="<name>"', text)
        self.s.save_vault_settings({'disabled_features': ['contacts']})  # it names a contact: off with Contacts
        self.assertNotIn('--set responsible=', agentsmd.render(self.s.agents_info()))

    def test_the_cli_is_named_relative_to_the_vault_so_no_path_needs_quoting(self):
        """It used to be the writing app's absolute path, shell-quoted for a folder with spaces in it (`/Apps/Task
        Manager/…`). A path relative to the vault is the same everywhere and has nothing to quote."""
        text = agentsmd.render(self.s.agents_info())
        self.assertIn(f'python3 {vaultshim.REL} check', text)
        self.assertNotIn("'", text.split('```bash\n', 1)[1].split('```', 1)[0])


class GatesTest(GuideBase):
    """SUP-5252: the guide gave each type's statuses and none of the moves between them, so an agent met the grammar
    as an exit 1. It publishes the moves (rules.TRANSITIONS) and what reaching a status takes (rules.CONDITIONS)."""

    def section(self, text, title):
        return text.split(f'\n{title}\n', 1)[1].split('\n## ', 1)[0]

    def test_each_type_with_a_graph_has_its_moves_and_the_rest_say_they_have_none(self):
        moves = self.section(agentsmd.render(self.s.agents_info()), '## Moves between statuses')
        for t, table in rules.TRANSITIONS.items():
            row = next(ln for ln in moves.splitlines() if ln.startswith(f'| `{t}` |'))
            for old, to in table.items():
                self.assertIn(f"{old} → {', '.join(sorted(to))}", row, f'{t} from {old}')
        # A type with statuses and no graph is not left out: its silence would read as "no rule".
        free = next(ln for ln in moves.splitlines() if 'any status to any other' in ln)
        for name, t in self.s.structure.types.items():
            if t.statuses and name not in rules.TRANSITIONS:
                self.assertIn(f'`{name}`', free)
        self.assertIn('The owner moves an item freely.', moves)

    def test_every_condition_is_a_row_and_names_types_and_statuses_the_vault_has(self):
        text = agentsmd.render(self.s.agents_info())
        conds = self.section(text, '### Conditions')
        types = self.s.structure.types
        for ts, reached, needs in rules.CONDITIONS:
            self.assertIn(f"| {agentsmd._cell(reached)} | {', '.join(f'`{t}`' for t in ts)} | {agentsmd._cell(needs)} |", conds)
            for t in ts:
                self.assertIn(t, types)
                if reached in types[t].statuses or ' ' not in reached:  # one status: one each of its types has
                    self.assertIn(reached, types[t].statuses, f'{t} has no status {reached}')
        # The two gates PR #375 added are said too: a pause names what ends it, a widening waits for its tasks.
        self.assertIn('`on_hold.resume_when`', conds)
        self.assertIn('no task of it open', conds)

    def test_a_row_drawn_from_a_gate_s_own_constant_follows_it(self):
        by = {reached: ts for ts, reached, _ in rules.CONDITIONS}
        self.assertEqual(set(by['OnHold']), rules.HOLDABLE)
        # SUP-5317: the types that keep the field, read from their properties; a prd or a goal could never meet it.
        keep = {name for name, t in self.s.structure.types.items() if any(p['key'] == 'discard_reason' for p in t.props)}
        self.assertEqual(set(by['Discarded']), keep)
        self.assertEqual(keep, {'initiative', 'project', 'story', 'support'})
        self.assertEqual(next(ts for ts, r, n in rules.CONDITIONS if 'serial' in n), rules.SERIAL)

    def test_the_moves_published_are_the_vault_s_own(self):
        """STY-5352: with a transitions.json, the table says this vault's moves, not the factory's."""
        with open(self.path('.task-manager/transitions.json'), 'w', encoding='utf-8') as f:
            json.dump({'transitions': {'support': {'ToDo': ['InProgress', 'Backlog', 'Discarded', 'Review']}}}, f)
        moves = self.section(agentsmd.render(self.s.agents_info()), '## Moves between statuses')
        row = next(ln for ln in moves.splitlines() if ln.startswith('| `support` |'))
        self.assertIn('ToDo → Backlog, Discarded, InProgress, Review', row)
        self.assertIn('Backlog → Discarded, InProgress, ToDo', row)  # a row not given stays the factory's

    def test_a_type_with_no_table_that_its_vault_gives_one_is_published_and_leaves_the_free_row(self):
        """SUP-5317: an error with rows of this vault has its moves said, and is no longer "any status to any other";
        a type that still has none stays in that row."""
        def free_and_rows():
            moves = self.section(agentsmd.render(self.s.agents_info()), '## Moves between statuses')
            return (next(ln for ln in moves.splitlines() if 'any status to any other' in ln),
                    [ln for ln in moves.splitlines() if ln.startswith('| `error` |')])
        free, rows = free_and_rows()
        self.assertIn('`error`', free)
        self.assertEqual(rows, [])
        with open(self.path('.task-manager/transitions.json'), 'w', encoding='utf-8') as f:
            json.dump({'transitions': {'error': {'open': ['mitigated'], 'mitigated': ['resolved']}}}, f)
        free, rows = free_and_rows()
        self.assertNotIn('`error`', free)
        self.assertIn('`task`', free)
        self.assertEqual(rows, ['| `error` | open → mitigated · mitigated → resolved |'])

    def test_a_type_turned_off_leaves_the_moves_and_the_conditions(self):
        s = Store(self.root, None, 'ticketing', enforce_structure=True, disabled_types=('hotfix',))
        text = agentsmd.render(s.agents_info())
        self.assertNotIn('| `hotfix` |', self.section(text, '## Moves between statuses'))
        self.assertNotIn('rollback_plan', text)
        self.assertNotIn('`hotfix`', self.section(text, '### Conditions'))

    def test_a_structure_with_no_gates_publishes_none(self):
        legacy = Store(copy_sample(LEGACY, os.path.join(self.tmp, 'legacy')), None, 'folders', enforce_structure=True)
        text = agentsmd.render(legacy.agents_info())
        self.assertNotIn('Moves between statuses', text)
        self.assertNotIn('(Moves between statuses, below)', text)


class CliListTest(GuideBase):
    """SUP-5315: the guide's commands were typed by hand and fell behind the CLI (`agents` was missing). Every
    subcommand of vault.parser(), and every flag of it, has to be on its line of the guide."""

    def test_every_subcommand_and_flag_of_the_cli_is_in_the_guide(self):
        text = agentsmd.render(self.s.agents_info())
        block = text.split('```bash\n', 1)[1].split('```', 1)[0]
        lines = block.splitlines()
        sub = next(a for a in vault.parser()._actions if a.__class__.__name__ == '_SubParsersAction')
        common = {'-C', '--vault', '--structure', '--json', '-h', '--help'}
        for name, p in sub.choices.items():
            mine = [ln for ln in lines if ln.startswith(f'python3 {vaultshim.REL} {name} ') or ln == f'python3 {vaultshim.REL} {name}']
            self.assertTrue(mine, f'the guide has no line for `{name}`')
            for a in p._actions:
                flags = [o for o in a.option_strings if o.startswith('--') and o not in common]
                if flags:
                    # the line of the command, or the comment line under it (find's flags are explained there)
                    at = lines.index(mine[0])
                    near = '\n'.join(lines[at:at + 2])
                    self.assertTrue(any(f in near for f in flags), f'`{name}` {flags[0]} is not on its line')
        for flag in ('-C <vault>', '--structure <id>', '--json'):  # the ones of every command, said once
            self.assertIn(flag, text)


class WorkflowGuideTest(GuideBase):
    """SUP-5307: the guide said what the vault allows and never where the owner writes how work is run. It says it
    when the vault names a place (Settings → Vaults → Workflow guide), and only then: no path is kept in the code."""

    def app(self):
        cfg = os.path.join(self.tmp, 'config.json')
        with open(cfg, 'w', encoding='utf-8') as f:
            json.dump({'root': self.root, 'vaults': [{'id': 'v', 'name': 'V', 'path': self.root, 'structure': 'ticketing'}],
                       'default_vault': 'v'}, f)
        patcher = mock.patch.object(server, 'CONFIG_PATH', cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        with contextlib.redirect_stdout(io.StringIO()):
            return server.App()

    def test_said_only_when_the_vault_names_one(self):
        self.assertNotIn('How work is run here', agentsmd.render(self.s.agents_info()))
        self.s.save_vault_settings({'workflow_guide': '`Docs/Workflow/`,\n  `00 Index` first'})
        text = agentsmd.render(self.s.agents_info())
        self.assertIn('## How work is run here', text)
        self.assertIn('written: `Docs/Workflow/`, `00 Index` first.', text)  # one line, whatever was saved
        self.assertLess(text.index('How work is run here'), text.index('## Read and write it'))
        self.assertEqual(self.s.agents_status()['workflow_guide'], '`Docs/Workflow/`,\n  `00 Index` first')

    def test_settings_saves_it_and_the_guide_says_it_at_once(self):
        app = self.app()
        app.store_for('v').set_agents_md(True)
        out = app.set_vault_settings('v', {'workflow_guide': '  Docs/Workflow/00 Index.md  '})
        self.assertEqual(out['settings']['workflow_guide'], 'Docs/Workflow/00 Index.md')
        self.assertIn('what to leave written: Docs/Workflow/00 Index.md. Read it', self.read('AGENTS.md'))
        app.set_vault_settings('v', {'workflow_guide': ''})
        self.assertNotIn('How work is run here', self.read('AGENTS.md'))
        for bad in (['a list'], 'x' * (vaultsettings.WORKFLOW_GUIDE_MAX + 1)):
            with self.subTest(bad=str(bad)[:12]), self.assertRaises(StoreError):
                app.set_vault_settings('v', {'workflow_guide': bad})


class FormatsTest(GuideBase):
    """The guide teaches the vault's formats from what the vault has: its bases, its architectures, its boards."""

    def test_each_base_says_what_a_note_needs_to_be_in_it(self):
        text = agentsmd.render(self.s.agents_info())
        self.assertIn('## Indexes (Obsidian Bases)', text)
        self.assertIn('| `Docs/Library/Library.base` | By topic, Cards, Repos | in `Docs/Library` · `topic` | `topic` | '
                      '`score`, `website`, `blurb`, `tool` |', text)
        self.assertIn('never edit a base, or a hand-written list in a note, to add a note to it', text)

    def test_a_base_by_file_class_names_the_value_and_one_that_cannot_be_read_says_so(self):
        os.makedirs(self.path('Docs/Links'))
        self.write('Docs/Links/Links.base', 'filters:\n  and:\n    - \'fileClass == "Bookmarks"\'\n    - file.hasTag("ai")\n'
                   'views:\n  - type: table\n    name: All\n    groupBy:\n      property: category\n'
                   '    order: [file.name, category, url, related_tool]\n')
        self.write('Docs/Links/Broken.base', 'views: [\n')
        text = agentsmd.render(self.s.agents_info())
        self.assertIn('| `Docs/Links/Links.base` | All | `#ai` · `fileClass: Bookmarks` | `category` | `category`, `url`, '
                      '`related_tool` |', text)
        self.assertRegex(text, r'\| `Docs/Links/Broken.base` \| — \| \(cannot be read: .+\) \| — \| — \|')

    def test_a_negated_filter_is_drawn_as_what_keeps_a_note_out(self):
        os.makedirs(self.path('Docs/Systems'))
        self.write('Docs/Systems/Systems.base', 'filters:\n  and:\n    - file.inFolder("Docs/Systems")\n'
                   '    - \'!file.inFolder("Docs/Systems/_template")\'\n'
                   'views:\n  - type: table\n    name: All\n    order: [file.name]\n')
        text = agentsmd.render(self.s.agents_info())
        self.assertIn('| `Docs/Systems/Systems.base` | All | in `Docs/Systems` · '
                      'not in `Docs/Systems/_template` | — | — |', text)

    def test_architectures_and_entities_come_from_the_structure(self):
        text = agentsmd.render(self.s.agents_info())
        self.assertIn('## Agentic systems: architectures and entities', text)
        self.assertIn('| `skill` | N2 | yes | `ski-` |', text)
        self.assertIn('| `gate` | N5 | proposed | — |', text)
        self.assertIn('`AP-1` is an anti-pattern', text)
        self.assertIn("never set it", text)

    def test_boards_are_listed_with_their_columns(self):
        self.s.save_custom_board('week', columns=[{'id': 'uncategorized', 'name': 'Uncategorized'}, {'id': 'w', 'name': 'Waiting'}])
        text = agentsmd.render(self.s.agents_info())
        self.assertIn('| `week` | Uncategorized, Waiting |', text)
        self.assertIn('never in the item\'s file', text)

    def test_a_legacy_vault_has_no_architecture_section(self):
        self.assertIsNone(Store(copy_sample(LEGACY, os.path.join(self.tmp, 'legacy')), None, 'folders').agents_info()['agentic'])


class FormatsCliTest(GuideBase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = vault.main(['-C', self.root, *argv], out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def test_base_prints_a_views_rows_grouped(self):
        code, out, _ = self.run_cli('base', 'Docs/Library/Library.base')
        self.assertEqual(code, 0)
        self.assertIn('4 results · views: By topic, Cards, Repos', out)
        self.assertIn('| **Books** (2) |', out)
        code, out, _ = self.run_cli('base', 'Docs/Library/Library.base', '--view', 'Repos')
        self.assertIn('1 results', out)
        self.assertEqual(self.run_cli('base', 'Docs/Library/Library.base', '--view', 'Nope')[0], 1)

    def test_board_places_a_card_by_column_name_and_takes_it_off(self):
        self.s.save_custom_board('week', columns=[{'id': 'uncategorized', 'name': 'Uncategorized'}, {'id': 'w', 'name': 'Waiting'}])
        it = next(i for i in self.s.items() if i['type'] == 'story')
        before = self.read(it['path'])
        code, out, _ = self.run_cli('board', 'week', '--place', f"{it['ref']}=waiting")
        self.assertEqual(code, 0)
        self.assertIn(f"- Waiting (`w`): {it['ref']}", out)
        self.assertEqual(self.read(it['path']), before, 'a card placed never writes the item')
        code, out, _ = self.run_cli('board', 'week', '--place', f"{it['ref']}=")
        self.assertIn('- Waiting (`w`): —', out)
        code, _, err = self.run_cli('board', 'week', '--place', f"{it['ref']}=Nowhere")
        self.assertEqual(code, 1)
        self.assertIn('has no column', err)
        self.assertIn('week: Uncategorized, Waiting', self.run_cli('board')[1])


class MergeTest(unittest.TestCase):
    BLOCK = f'{agentsmd.START}\n# Generated\n{agentsmd.END}\n'

    def test_the_owners_text_around_the_block_stays_byte_for_byte(self):
        mine = '# My notes\n\nKeep replies short.\n'
        merged = agentsmd.merge(mine, self.BLOCK)
        self.assertTrue(merged.startswith(mine))
        self.assertEqual(agentsmd.strip(merged), mine)
        around = f'Before\n\n{self.BLOCK}\nAfter, by hand.\n'
        newer = agentsmd.merge(around, self.BLOCK.replace('Generated', 'Generated again'))
        self.assertEqual(newer, around.replace('Generated', 'Generated again'))
        self.assertEqual(agentsmd.merge(newer, self.BLOCK), around)

    def test_an_empty_file_is_the_block_and_a_file_without_one_is_left_as_it_is(self):
        self.assertEqual(agentsmd.merge('', self.BLOCK), self.BLOCK)
        self.assertEqual(agentsmd.strip(self.BLOCK), '')
        self.assertEqual(agentsmd.strip('no block\n'), 'no block\n')
        self.assertIsNone(agentsmd.block_of('no block'))
        self.assertEqual(agentsmd.block_of(f'x\n{self.BLOCK}y\n'), self.BLOCK)


class OnOffTest(GuideBase):
    def test_on_writes_both_files_and_the_vault_still_matches_without_a_warning(self):
        status = self.s.set_agents_md(True)
        self.assertEqual(status, {'on': True, 'file': 'AGENTS.md', 'claude': True, 'workflow_guide': ''})
        self.assertEqual(self.read('CLAUDE.md'), '@AGENTS.md\n')
        check = self.s.check()
        self.assertTrue(check['ok'])
        self.assertEqual([w for w in check['warnings'] if w['path'] in ('AGENTS.md', 'CLAUDE.md')], [])
        self.assertFalse(any(it['path'] in ('AGENTS.md', 'CLAUDE.md') for it in self.s.items()))

    def test_the_owners_files_are_kept_and_off_takes_away_only_what_on_added(self):
        self.write('AGENTS.md', '# Mine\n')
        self.write('CLAUDE.md', 'Talk like a pirate.\n')
        self.s.set_agents_md(True)
        self.assertEqual(self.read('CLAUDE.md'), 'Talk like a pirate.\n', 'its own CLAUDE.md is never touched')
        self.assertTrue(self.read('AGENTS.md').startswith('# Mine\n'))
        self.assertFalse(self.s.set_agents_md(False)['on'])
        self.assertEqual(self.read('AGENTS.md'), '# Mine\n')
        self.assertEqual(self.read('CLAUDE.md'), 'Talk like a pirate.\n')

    def test_off_on_a_guide_alone_sends_both_files_to_the_trash(self):
        self.s.set_agents_md(True)
        self.s.set_agents_md(False)
        self.assertFalse(os.path.exists(self.path('AGENTS.md')) or os.path.exists(self.path('CLAUDE.md')))
        self.assertEqual(len([n for n in os.listdir(os.path.join(self.root, '.task-manager', 'trash', 'files')) if not n.endswith('.json')]), 2)

    def test_refresh_writes_only_when_what_it_says_changed(self):
        self.assertFalse(self.s.refresh_agents_md(), 'a vault without the guide is left alone')
        self.assertFalse(os.path.exists(self.path('AGENTS.md')))
        self.assertFalse(os.path.exists(vaultshim.path(self.root)), 'and gets no shim either')
        self.s.set_agents_md(True)
        self.assertTrue(os.path.isfile(vaultshim.path(self.root)), 'on puts the CLI the block names in the vault')
        os.remove(vaultshim.path(self.root))
        before = os.stat(self.path('AGENTS.md'))
        self.assertFalse(self.s.refresh_agents_md())
        self.assertEqual(os.stat(self.path('AGENTS.md')).st_ino, before.st_ino, 'nothing changed: not written')
        self.assertTrue(os.path.isfile(vaultshim.path(self.root)), 'a shim that went missing comes back on a refresh')
        self.s.create('project', 'Mobile App', {'project_key': 'MOB'})
        self.assertTrue(self.s.refresh_agents_md())
        self.assertIn('| MOB | Mobile App | `Mobile App` |', self.read('AGENTS.md'))
        self.assertFalse(self.s.refresh_agents_md(), 'the same text whichever copy of the app writes it (SUP-407)')
        self.s.set_agents_md(False)
        self.assertFalse(os.path.exists(vaultshim.path(self.root)), 'off takes the shim away too')


class LinkedGuideTest(GuideBase):
    def test_a_guide_that_is_a_link_is_never_written_through(self):
        outside = os.path.join(self.tmp, 'outside.md')
        with open(outside, 'w', encoding='utf-8') as f:
            f.write(f'not the vault\'s\n{agentsmd.START}\nold\n{agentsmd.END}\n')
        os.symlink(outside, self.path('AGENTS.md'))
        os.symlink(outside, self.path('CLAUDE.md'))
        with open(outside, encoding='utf-8') as f:
            before = f.read()
        self.assertFalse(agentsmd.is_on(self.root))
        self.assertFalse(self.s.refresh_agents_md())
        with self.assertRaises(StoreError) as e:
            self.s.set_agents_md(True)
        self.assertEqual(e.exception.status, 409)
        self.s.set_agents_md(False)
        with open(outside, encoding='utf-8') as f:
            self.assertEqual(f.read(), before, 'the file the links point at is untouched')
        self.assertTrue(os.path.islink(self.path('AGENTS.md')) and os.path.islink(self.path('CLAUDE.md')))


    def test_a_dangling_claude_md_link_never_makes_its_target(self):
        target = os.path.join(self.tmp, 'elsewhere', 'made-by-the-app.md')
        os.makedirs(os.path.dirname(target))
        os.symlink(target, self.path('CLAUDE.md'))
        self.s.set_agents_md(True)
        self.assertFalse(os.path.exists(target), 'nothing written where the link points')
        self.assertTrue(os.path.islink(self.path('CLAUDE.md')))
        self.assertEqual(os.listdir(os.path.dirname(target)), [], 'not even a temporary file')


class LegacyGuideTest(GuideBase):
    sample, structure = LEGACY, 'folders'

    def test_a_legacy_vault_gets_its_own_types_and_still_matches(self):
        self.s.set_agents_md(True)
        text = self.read('AGENTS.md')
        self.assertIn('(Initiatives)', text)
        for name in self.s.structure.types:
            self.assertIn(f'| `{name}` ', text)
        self.assertTrue(self.s.check()['ok'])
        self.assertEqual([w for w in self.s.check()['warnings'] if w['path'] in ('AGENTS.md', 'CLAUDE.md')], [])


class ServerAndCliTest(GuideBase):
    def test_the_route_turns_it_on_and_off_and_the_status_says_so(self):
        route = server.ROUTES[('POST', '/api/vault/agents')]
        self.assertTrue(route(self.s, {}, {'on': True})['on'])
        self.assertIn(f'python3 {vaultshim.REL}', self.read('AGENTS.md'))
        self.assertFalse(route(self.s, {}, {'on': False})['on'])

    def test_a_poke_refreshes_the_guide_after_a_quiet_moment_and_only_an_opted_in_one(self):
        refresh = server.AgentsRefresh()
        refresh.DELAY = 0.05
        refresh.poke(self.s)
        self.assertEqual(refresh._timers, {}, 'no guide: nothing scheduled')
        self.s.set_agents_md(True)
        self.s.create('project', 'Mobile App', {'project_key': 'MOB'})
        refresh.poke(self.s)
        refresh.poke(self.s)  # a burst is one refresh
        self.assertEqual(len(refresh._timers), 1)
        deadline = time.time() + 10
        while '| MOB |' not in self.read('AGENTS.md') and time.time() < deadline:
            time.sleep(0.05)
        self.assertIn('| MOB |', self.read('AGENTS.md'))

    def cli(self, *argv, code=0):
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(vault.main(['-C', self.root, *argv], out=out, err=err), code, err.getvalue())
        return out.getvalue()

    def test_the_cli_prints_turns_on_and_refreshes_after_its_own_writes(self):
        self.assertIn(agentsmd.START, self.cli('agents', '--print'))
        self.assertFalse(os.path.exists(self.path('AGENTS.md')), '--print writes nothing')
        self.assertIn('No guide', self.cli('agents'))
        self.cli('agents', '--on')
        self.cli('new', 'project', 'Mobile App', '--set', 'project_key=MOB')
        self.assertIn('| MOB | Mobile App |', self.read('AGENTS.md'))
        self.cli('agents', '--off')
        self.assertFalse(os.path.exists(self.path('AGENTS.md')))

    def test_the_commands_the_guide_gives_run_as_written_from_the_vault(self):
        """End to end, through the shim and a shell: the line as an agent's shell runs it, from the vault's folder as
        the guide says to. This checkout stands in for the installed app ($TASK_MANAGER_APP), so the test says nothing
        about what happens to be installed on the machine it runs on."""
        self.s.set_agents_md(True)
        env = {k: v for k, v in os.environ.items() if k != 'TM_VAULT'}
        env['TASK_MANAGER_APP'] = APP_DIR
        block = self.read('AGENTS.md').split('```bash\n', 1)[1].split('```', 1)[0]
        for name in ('overview', 'check'):
            line = next(ln for ln in block.splitlines() if re.search(rf' {name}\b', ln)).split('#')[0].strip()
            cmd = line.replace('python3 ', f'{sys.executable} ', 1)
            run = subprocess.run(cmd, shell=True, cwd=self.root, capture_output=True, text=True, timeout=120, env=env)
            self.assertEqual(run.returncode, 0, f'{cmd}\n{run.stderr}')
            if name == 'overview':
                self.assertIn('Projects vault', run.stdout)
        # And by its full path from outside the vault: no -C, no $TM_VAULT, and it still answers for its own vault.
        far = subprocess.run([sys.executable, vaultshim.path(self.root), 'overview'], cwd=self.tmp,
                             capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(far.returncode, 0, far.stderr)
        self.assertIn('Projects vault', far.stdout)


if __name__ == '__main__':
    unittest.main()
