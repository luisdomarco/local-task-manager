"""The Ticketing structure (tm/structures/ticketing): files in the native format of the Projects vault's Docs/ticketing-second-brain,
read and written by the Store without losing a byte it did not mean to change."""
import difflib
import json
import os
import tempfile
import unittest
import unittest.mock
from datetime import date

from tm import frontmatter as fm
from tm.store import Store, StoreError
from tm.structures.ticketing import rules, specs, wikilinks

ROOT_FOLDERS = ('Tasks', 'Notes', 'Meetings', 'Inbox', 'Activities', 'Work log')


def read(root, rel):
    with open(os.path.join(root, rel), encoding='utf-8') as f:
        return f.read()


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


# A story its gate lets into ToDo: a scenario written and its spec impact declared.
READY_BODY = '## Acceptance criteria\n\n#### Scenario: Pay\n- **WHEN** the cart goes to checkout\n- **THEN** it is one page\n'
READY = {'spec_impact': 'none: a test'}


class TicketingBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        for d in ROOT_FOLDERS:
            os.makedirs(os.path.join(self.root, d))
        # A vault from before short ids (an ids.json without the number's mark): these tests are of its long ids,
        # KEY-TYPE-NNN. A new vault numbers its items: tests/test_short_ids.py.
        write(self.root, '.task-manager/ids.json', '{}\n')
        self.s = Store(self.root, structure='ticketing', enforce_structure=True)
        self.hb = self.s.create('project', 'Internal Tools', {'project_key': 'HB', 'project_kind': 'system'})
        self.ecd = self.s.create('project', 'Acme Web', {'project_key': 'ECD', 'project_kind': 'product'})

    def changed_keys(self, before, after):
        """The frontmatter keys whose lines differ between two texts of one file."""
        out = set()
        for line in difflib.unified_diff(before.split('\n'), after.split('\n'), lineterm='', n=0):
            if line[:1] in '+-' and not line.startswith(('+++', '---')):
                key = line[1:].split(':', 1)[0].strip()
                out.add(key)
        return out


class PinsTest(TicketingBase):
    def test_a_project_is_pinned_by_its_key(self):
        """A project's id is its key (HB), neither a number nor a long id: pinning it once failed with "not an item id"."""
        self.assertEqual(self.hb['id'], 'HB')
        self.assertEqual(self.s.save_pins(['HB', 'ECD'])['items'], ['HB', 'ECD'])
        self.assertEqual(self.s.pins()['items'], ['HB', 'ECD'])
        self.assertEqual(self.s.save_sidebar_order(['ECD'])['items'], ['ECD'])
        with self.assertRaises(StoreError):  # a key no project has is still refused
            self.s.save_pins(['ZZ'])


class LayoutTest(TicketingBase):
    def test_a_project_is_its_folder_note_and_type_folders(self):
        self.assertEqual(self.hb['path'], 'Internal Tools/00 Internal Tools.md')
        self.assertEqual((self.hb['type'], self.hb['fields']['project']), ('project', 'HB'))
        # Its type folders come each with its first file (what it holds follows from its initiatives' kinds).
        self.assertEqual(os.listdir(os.path.join(self.root, 'Acme Web')), ['00 Acme Web.md'])
        self.assertTrue(self.s.check()['ok'], self.s.check())
        with self.assertRaises(StoreError):  # a key is unique
            self.s.create('project', 'Other', {'project_key': 'HB'})

    def test_tickets_get_their_project_key_and_root_types_do_not(self):
        sup = self.s.create('support', 'El gate falla', {'project': 'HB'})
        ini = self.s.create('initiative', 'Curación', {'initiative_kind': 'product', 'project': 'HB'})
        sup2 = self.s.create('support', 'Otro', {'project': 'ECD'})
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        self.assertEqual([sup['id'], ini['id'], sup2['id'], task['id']], ['HB-SUP-001', 'HB-INI-001', 'ECD-SUP-001', 'TSK-001'])
        self.assertEqual(sup['path'], 'Internal Tools/Support/HB-SUP-001 El gate falla.md')
        self.assertEqual(task['path'], 'Tasks/TSK-001 Revisar.md')
        self.assertEqual(task['fields']['project'], 'HB')
        loose = self.s.create('support', 'Sin proyecto', {})  # in no project: its type's folder at the top, its bare prefix
        self.assertEqual((loose['id'], loose['path'], loose['fields']['project']), ('SUP-001', 'Support/SUP-001 Sin proyecto.md', None))
        self.assertIn('\nproject: ""', read(self.root, loose['path']))
        self.assertTrue(self.s.check()['ok'], self.s.check())

    def test_a_new_ticket_is_its_template_filled_in(self):
        sup = self.s.create('support', 'Algo se rompe', {'project': 'HB', 'level': 'C1', 'origin': 'ci'}, body='Se rompe al crear.')
        text = read(self.root, sup['path'])
        f = fm.parse(fm.split(text)[0])
        self.assertEqual(f['fileClass'], 'Ticket Support')
        self.assertEqual(f['id'], 'HB-SUP-001')
        self.assertEqual(f['project'], '[[00 Internal Tools]]')
        self.assertEqual(f['status_ticket'], '1. Backlog')
        self.assertEqual((f['level'], f['level_base'], f['origin']), ('C1', 'C1', 'ci'))
        self.assertEqual(f['due'], date.today().isoformat())  # C1: support_due_days 0
        self.assertTrue(text.endswith('---\n\nSe rompe al crear.\n'), text[-80:])  # the body given, and no title nor Related
        self.assertNotIn('# HB-SUP-001', text)
        self.assertNotIn('## Related', text)
        self.assertIn('# C1 · C2 · C3', text)  # the template's comments stay

    def test_plans_and_analyses_have_an_id_as_every_ticket(self):
        ini = self.s.create('initiative', 'Curación de decisions', {'initiative_kind': 'product', 'project': 'HB'})
        plan = self.s.create('plan', 'Curar en dos pasos', {'related_to': ini['id']})
        self.assertEqual((plan['id'], plan['path']), ('HB-PLN-001', 'Internal Tools/Plans/HB-PLN-001 Curar en dos pasos.md'))
        self.assertEqual(plan['fields']['related_to'], ini['id'])
        text = read(self.root, plan['path'])
        self.assertIn('item: "[[HB-INI-001 Curación de decisions]]"', text)  # what it executes
        self.assertNotIn('# HB-PLN-001', text)  # the title is the file's name, not a heading
        self.assertIn('The *why* is in what it executes ([[HB-INI-001 Curación de decisions]])', text)
        an = self.s.create('analysis', 'Revisión P1', {'project': 'HB', 'kind': 'review'})
        self.assertEqual((an['id'], an['path']), ('HB-ANL-001', 'Internal Tools/Analyses/HB-ANL-001 Revisión P1.md'))
        self.assertNotIn('# HB-ANL-001', read(self.root, an['path']))
        renamed = self.s.update(an['key'], {'subject': 'Revisión P2'})
        self.assertEqual(renamed['path'], 'Internal Tools/Analyses/HB-ANL-001 Revisión P2.md')  # named by its title, as a ticket
        self.assertTrue(self.s.check()['ok'], self.s.check())

    def test_a_plan_or_an_analysis_from_before_ids_keeps_its_name(self):
        ini = self.s.create('initiative', 'Curación de decisions', {'initiative_kind': 'product', 'project': 'HB'})
        plan_rel, an_rel = 'Internal Tools/Plans/HB-INI-001 Plan.md', 'Internal Tools/Analyses/2026-10-12 Revisión P1.md'
        write(self.root, plan_rel, '---\nfileClass: Ticket Plan\nitem: "[[HB-INI-001 Curación de decisions]]"\n'
              'project: "[[00 Internal Tools]]"\ncreation_date: 2026-10-01\nupdated_date: 2026-10-01\n---\n\n# Plan\n')
        write(self.root, an_rel, '---\nfileClass: Ticket Analysis\ntitle: "Revisión: P1"\nproject: "[[00 Internal Tools]]"\n'
              'creation_date: 2026-10-12\nupdated_date: 2026-10-12\n---\n\n# Revisión: P1\n')
        plan, an = self.s.read(plan_rel), self.s.read(an_rel)
        self.assertEqual((plan['id'], plan['key'], plan['title'], plan['fields']['related_to']), (None, plan_rel, 'HB-INI-001 Plan', ini['id']))
        self.assertEqual((an['id'], an['key'], an['title']), (None, an_rel, 'Revisión: P1'))
        self.assertTrue(self.s.check()['ok'], self.s.check())  # no id, and named as it was: not a finding
        self.assertEqual(self.s.assign_missing_ids(), [])  # the app never numbers one (tools/migrate_short_ids.py does)
        self.assertEqual(self.s.update(an_rel, {'subject': 'Revisión P2'})['path'], 'Internal Tools/Analyses/2026-10-12 Revisión P2.md')
        self.assertEqual(self.s.update(plan_rel, {'subject': 'Otro'})['path'], plan_rel)  # named after its item, not its title
        self.assertEqual(self.s.create('plan', 'Nuevo', {'related_to': ini['id']})['id'], 'HB-PLN-001')  # a new one has an id


class ProjectNoteTest(TicketingBase):
    def test_a_new_project_note_keeps_its_description_with_no_title_heading(self):
        p = self.s.create('project', 'Web Shop', {'project_key': 'WEB'}, 'What we sell online.\n')
        with open(os.path.join(self.root, p['path']), encoding='utf-8') as f:
            text = f.read()
        self.assertNotIn('# Web Shop', text)
        self.assertTrue(text.endswith('---\n\nWhat we sell online.\n'), text[-60:])

    def test_renaming_a_project_renames_its_folder_and_what_links_it(self):
        story = self.s.create('story', 'Pagar', {'project': 'ECD'})
        task = self.s.create('task', 'Revisar', {'project': 'ECD'})
        write(self.root, 'Acme Web/Docs/Arquitectura.md', '# Arquitectura\n')
        self.s.update(task['key'], {'docs': ['Acme Web/Docs/Arquitectura.md']})
        out = self.s.update(self.ecd['key'], {'subject': 'R&D: Lab'})
        self.assertEqual(out['path'], 'R&D Lab/00 R&D Lab.md')  # a name with & is a name; ':' cannot be in one
        self.assertEqual(out['title'], 'R&D Lab')
        self.assertFalse(os.path.exists(os.path.join(self.root, 'Acme Web')))
        self.assertEqual(self.s.read(story['id'])['path'], f"R&D Lab/Stories/{os.path.basename(story['path'])}")
        self.assertIn('[[00 R&D Lab]]', read(self.root, task['path']))  # a ticket outside the folder links it by its new name
        self.assertEqual(self.s.read(task['id'])['fields']['docs'], ['[[R&D Lab/Docs/Arquitectura]]'])
        self.assertEqual(self.s.read(task['id'])['fields']['project'], 'ECD')
        self.assertTrue(self.s.check()['ok'])

    def test_a_project_rename_onto_a_taken_or_own_folder_is_refused_and_changes_nothing(self):
        for name, status in (('Internal Tools', 409), ('Tasks', 400), ('tasks', 400)):
            with self.subTest(name=name):
                with self.assertRaises(StoreError) as e:
                    self.s.update(self.ecd['key'], {'subject': name})
                self.assertEqual(e.exception.status, status)
                self.assertEqual(self.s.read(self.ecd['key'])['title'], 'Acme Web')
                self.assertTrue(self.s.check()['ok'])

    def test_a_project_rename_that_only_changes_case_is_not_a_clash(self):
        out = self.s.update(self.ecd['key'], {'subject': 'ACME web'})
        self.assertEqual(out['path'], 'ACME web/00 ACME web.md')
        self.assertIn('ACME web', os.listdir(self.root))
        self.assertTrue(self.s.check()['ok'])


class RoundTripTest(TicketingBase):
    def test_a_status_change_touches_only_status_log_and_dates(self):
        sup = self.s.create('support', 'Algo', {'project': 'HB'})
        before = read(self.root, sup['path'])
        out = self.s.update(sup['id'], {'status': 'InProgress'}, by='owner')  # as the page does
        after = read(self.root, sup['path'])
        changed = self.changed_keys(before, after)  # updated_date is a date: the same day, the same line
        self.assertTrue({'status_ticket', 'status_log'} <= changed <= {'status_ticket', 'status_log', 'updated_date'}, changed)
        self.assertEqual(out['fields']['status'], 'InProgress')
        f = fm.parse(fm.split(after)[0])
        self.assertEqual(f['status_ticket'], '4. InProgress')
        # `at` carries the minute the move happened (SUP-2056); `date` is still the day.
        entry, = f['status_log']
        self.assertEqual(entry['at'][:10], entry['date'])
        self.assertEqual({k: v for k, v in entry.items() if k != 'at'},
                         {'date': date.today().isoformat(), 'from': '1. Backlog', 'to': '4. InProgress', 'by': 'owner'})
        self.assertEqual(fm.split(before)[1], fm.split(after)[1])  # the body untouched

    def test_a_comment_leaves_its_item_file_as_it_was(self):
        # Comments are files of their own (tm/comments.py, tests/test_comments.py): commenting and editing one never
        # touch the ticket's file.
        sup = self.s.create('support', 'Algo', {'project': 'HB'})
        before = read(self.root, sup['path'])
        c = self.s.add_comment(sup['id'], 'one')['comment']
        self.s.edit_comment(sup['id'], c['id'], 'one, edited')
        self.assertEqual(read(self.root, sup['path']), before)
        self.assertEqual(self.s.item_comments(sup['id'])['comments'][0]['text'], 'one, edited')

    def test_unknown_keys_comments_and_hand_written_lines_survive(self):
        sup = self.s.create('support', 'Algo', {'project': 'HB'})
        path = os.path.join(self.root, sup['path'])
        text = read(self.root, sup['path']).replace('area: ""', 'area: ""\nmy_own_key: keep me   # and my comment')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        self.s.update(sup['id'], {'labels': ['gate'], 'level_reason': 'blocks every run'})
        after = read(self.root, sup['path'])
        self.assertIn('my_own_key: keep me   # and my comment', after)
        f = fm.parse(fm.split(after)[0])
        self.assertEqual((f['tags'], f['level_reason']), (['gate'], 'blocks every run'))

    def test_a_file_written_by_hand_is_read_with_its_links(self):
        write(self.root, 'Internal Tools/Initiatives/HB-INI-094 Curación.md',
              '---\nfileClass: Ticket Initiative\nid: "HB-INI-094"\nproject: "[[00 Internal Tools]]"\nstatus_ticket: "2. ToDo"\n'
              'status_log:\n  - date: 2026-10-10\n    from: 1. Backlog\n    to: 2. ToDo\n    by: owner\npriority: P1\n'
              'tags: [arbol]\ncreation_date: 2026-10-01\nupdated_date: 2026-10-10\n---\n\nBody\n')
        write(self.root, 'Tasks/TSK-007 Revisar.md',
              '---\nfileClass: Ticket Task\nid: "TSK-007"\nrelated_to: "[[HB-INI-094 Curación|la curación]]"\n'
              'relations: ["[[HB-INI-094 Curación#Plan]]", "[[Nota que no existe]]"]\nstatus_ticket: "1. Backlog"\n---\n')
        ini = self.s.read('HB-INI-094')
        self.assertEqual((ini['title'], ini['fields']['status'], ini['fields']['priority'], ini['fields']['labels']),
                         ('Curación', 'ToDo', 'P1', ['arbol']))
        self.assertEqual((ini['fields']['created_at'], ini['fields']['project']), ('2026-10-01', 'HB'))
        task = self.s.read('TSK-007')
        self.assertEqual(task['fields']['related_to'], 'HB-INI-094')  # an alias and a heading still name the note
        self.assertEqual(task['fields']['relations'], ['HB-INI-094'])
        self.s.update('TSK-007', {'labels': ['x']})  # a change elsewhere never drops the link nobody answers to
        self.assertIn('[[Nota que no existe]]', read(self.root, 'Tasks/TSK-007 Revisar.md'))
        self.s.update('TSK-007', {'relations': ['HB-INI-094']})
        self.assertIn('[[Nota que no existe]]', read(self.root, 'Tasks/TSK-007 Revisar.md'))

    def test_renaming_rewrites_every_link_and_keeps_copies(self):
        sup = self.s.create('support', 'El gate falla', {'project': 'HB'})
        task = self.s.create('task', 'Revisar', {'related_to': sup['id']})
        write(self.root, 'Notes/NOTE-001 Nota.md', '---\nfileClass: Ticket Note\nid: "NOTE-001"\n---\n\nVer [[HB-SUP-001 El gate falla|el SUP]] y [[HB-SUP-001 El gate falla 2]].\n')
        out = self.s.update(sup['id'], {'subject': 'El gate de una unidad nueva'})
        self.assertEqual(out['path'], 'Internal Tools/Support/HB-SUP-001 El gate de una unidad nueva.md')
        self.assertFalse(os.path.exists(os.path.join(self.root, sup['path'])))
        self.assertIn('[[HB-SUP-001 El gate de una unidad nueva]]', read(self.root, task['path']))
        note = read(self.root, 'Notes/NOTE-001 Nota.md')
        self.assertIn('[[HB-SUP-001 El gate de una unidad nueva|el SUP]]', note)
        self.assertIn('[[HB-SUP-001 El gate falla 2]]', note)  # another note's name, untouched
        backups = os.path.join(self.root, '.task-manager', 'backup')
        copies = [os.path.join(d, f) for d, _, fs in os.walk(backups) for f in fs]
        self.assertEqual(len(copies), 3)  # the renamed file and the two that linked to it, as they were
        self.assertTrue(self.s.check()['ok'])

    def test_the_vault_check_blocks_what_does_not_belong(self):
        self.assertTrue(self.s.check()['ok'])
        cases = {
            'Random/x.md': 'unexpected_folder',
            'Internal Tools/Support/HB-INI-009 Wrong.md': 'wrong_folder',
            'Internal Tools/Support/ECD-SUP-009 Other key.md': 'bad_id',
            'Internal Tools/Support/HB-SUP-010Wrong.md': 'bad_name',  # `HB-SUP-010.md` alone is fine: no title
            'Tasks/TSK-1 Short.md': 'bad_id',
        }
        bodies = {
            'Random/x.md': '---\nfileClass: Ticket Note\n---\n',
            'Internal Tools/Support/HB-INI-009 Wrong.md': '---\nfileClass: Ticket Initiative\nid: "HB-INI-009"\n---\n',
            'Internal Tools/Support/ECD-SUP-009 Other key.md': '---\nfileClass: Ticket Support\nid: "ECD-SUP-009"\n---\n',
            'Internal Tools/Support/HB-SUP-010Wrong.md': '---\nfileClass: Ticket Support\nid: "HB-SUP-010"\n---\n',
            'Tasks/TSK-1 Short.md': '---\nfileClass: Ticket Task\nid: "TSK-1"\n---\n',
        }
        for rel, kind in cases.items():
            with self.subTest(rel):
                write(self.root, rel, bodies[rel])
                found = [f['kind'] for f in self.s.check()['blocking']]
                self.assertIn(kind, found)
                os.remove(os.path.join(self.root, rel))
                if rel.startswith('Random/'):
                    os.rmdir(os.path.join(self.root, 'Random'))
        write(self.root, '00 Index Tickets.md', '# index\n')
        write(self.root, '00 Tickets.base', 'views: []\n')
        self.assertTrue(self.s.check()['ok'])
        os.rmdir(os.path.join(self.root, 'Notes'))
        r = self.s.check()
        self.assertEqual((r['missing_folders'], r['can_create_folders']), (['Notes'], True))
        with self.assertRaises(StoreError):  # read-only until it matches
            self.s.create('task', 'No', {})


class RulesTest(TicketingBase):
    def test_support_level_goes_up_and_moves_the_due_date(self):
        sup = self.s.create('support', 'Algo', {'project': 'HB', 'level': 'C3'})
        self.assertEqual(sup['fields']['due'], (date.today().fromordinal(date.today().toordinal() + 30)).isoformat())
        up = self.s.update(sup['id'], {'level': 'C2'})
        self.assertEqual(up['fields']['due'], (date.today().fromordinal(date.today().toordinal() + 7)).isoformat())
        with self.assertRaises(StoreError):  # more than one above where it was born
            self.s.update(sup['id'], {'level': 'C1'})
        with self.assertRaises(StoreError):  # down, without a new reason
            self.s.update(sup['id'], {'level': 'C3'})
        self.assertEqual(self.s.update(sup['id'], {'level': 'C3', 'level_reason': 'not that bad after all'})['fields']['level'], 'C3')

    def test_the_same_signature_is_one_more_occurrence(self):
        first = self.s.create('support', 'Gate', {'project': 'HB', 'signature': 'gate|unit'})
        again = self.s.create('support', 'Gate again', {'project': 'HB', 'signature': 'gate|unit'}, body='seen on run 42')
        self.assertEqual((again['id'], again['fields']['occurrences']), (first['id'], 2))
        self.assertIn('seen on run 42', read(self.root, again['path']))
        third = self.s.create('support', 'Gate 3', {'project': 'HB', 'signature': 'gate|unit'})
        self.assertEqual((third['fields']['occurrences'], third['fields']['level']), (3, 'C1'))  # 3 occurrences: one level up
        other = self.s.create('support', 'Gate ECD', {'project': 'ECD', 'signature': 'gate|unit'})
        self.assertNotEqual(other['id'], first['id'])  # another project's ticket

    def test_transitions_and_their_gates(self):
        sup = self.s.create('support', 'Algo', {'project': 'HB'})
        with self.assertRaises(StoreError):
            self.s.update(sup['id'], {'status': 'Done'})  # Backlog → Done is not a move
        with self.assertRaises(StoreError):
            self.s.update(sup['id'], {'status': 'Discarded'})  # without a reason
        with self.assertRaises(StoreError):
            self.s.update(sup['id'], {'status': 'OnHold'})  # without why
        with self.assertRaises(StoreError) as cm:  # a reason, but nothing that brings it back (SUP-5309)
            self.s.update(sup['id'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'waiting on CI'}})
        self.assertIn('what brings it back', str(cm.exception))
        self.assertEqual(self.s.read(sup['id'])['fields']['status'], 'Backlog')
        held = self.s.update(sup['id'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'waiting on CI', 'resume_when': 'CI is green'}})
        self.assertEqual(held['fields']['status'], 'OnHold')
        gone = self.s.update(sup['id'], {'status': 'Discarded', 'discard_reason': 'not reproducible'})
        self.assertEqual((gone['fields']['disposition'], gone['fields']['resolution']), ('discard', 'discarded'))
        ini = self.s.create('initiative', 'Algo', {'initiative_kind': 'product', 'project': 'HB'})
        with self.assertRaises(StoreError) as cm:
            self.s.update(ini['id'], {'status': 'ToDo'})
        self.assertIn('at least one story', str(cm.exception))  # the template gives it a size and a regime; a story it must be given

    def test_the_owner_moves_freely_an_agent_through_the_gates(self):
        ini = self.s.create('initiative', 'Algo', {'initiative_kind': 'product', 'project': 'HB'})
        with self.assertRaises(StoreError):
            self.s.update(ini['id'], {'status': 'InProgress'})  # an agent (the Store's default): Backlog → ToDo first
        moved = self.s.update(ini['id'], {'status': 'InProgress'}, by='owner')  # the owner, in the app
        self.assertEqual(moved['fields']['status'], 'InProgress')
        sup = self.s.create('support', 'Otro', {'project': 'HB'})
        self.assertEqual(self.s.update(sup['id'], {'status': 'Discarded'}, by='owner')['fields']['status'], 'Discarded')  # no reason asked
        log = fm.parse(fm.split(read(self.root, moved['path']))[0])['status_log']
        self.assertEqual(log[-1]['by'], 'owner')
        story = self.s.create('story', 'Una', {'project': 'HB', 'related_to': ini['id']})
        with self.assertRaises(StoreError):
            self.s.update(story['id'], {'status': 'ToDo'}, by='agent')  # its gate: no scenario, no spec impact
        self.assertEqual(self.s.update(story['id'], {'status': 'ToDo'}, by='owner')['fields']['status'], 'ToDo')

    def test_the_readiness_gate_is_not_walked_around_through_onhold(self):
        """SUP-392: the gate was written on one edge (Backlog → ToDo), so Backlog → OnHold → InProgress started the
        work with none of it. It is a condition of the status reached, so every way into work asks for it."""
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD',  # product: size, regime, premise, a story
                                                       'objective': 'checkout takes a card end to end'})
        self.s.create('story', 'Pay', {'project': 'ECD', 'related_to': ini['id']})
        with self.assertRaises(StoreError) as cm:
            self.s.update(ini['id'], {'status': 'ToDo'})
        self.assertIn('an initiative is ready (ToDo) only with its premise verified', str(cm.exception))
        held = self.s.update(ini['id'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'any reason at all', 'resume_when': 'it is unblocked'}})
        self.assertEqual(held['fields']['status'], 'OnHold')  # a pause still asks only for its reason
        for status in ('InProgress', 'ToDo', 'Review'):  # and every way out of it asks what Backlog → ToDo asks
            with self.assertRaises(StoreError) as cm:
                self.s.update(ini['id'], {'status': status})
            self.assertIn(f'an initiative is ready ({status}) only with its premise verified', str(cm.exception))
        self.assertEqual(self.s.read(ini['id'])['fields']['status'], 'OnHold')  # refused, and nothing written
        # The honest path is no harder: once verified and fresh, a pause resumes with no second verification.
        self.s.update(ini['id'], {'premise': 'verified', 'premise_verified': f'{date.today().isoformat()} @ abc123'})
        self.assertEqual(self.s.update(ini['id'], {'status': 'ToDo'})['fields']['status'], 'ToDo')
        self.s.update(ini['id'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'waiting on CI', 'resume_when': 'it is unblocked'}})
        self.assertEqual(self.s.update(ini['id'], {'status': 'InProgress'})['fields']['status'], 'InProgress')

    def test_promote_and_close_with_what_it_became(self):
        sup = self.s.create('support', 'Algo serio', {'project': 'ECD', 'level': 'C1'})
        out = self.s.item_action('promote', sup['id'])
        ini, sup = out['created'], out['support']
        self.assertEqual((ini['id'], ini['fields']['priority'], ini['fields']['origin']), ('ECD-INI-001', 'P0', sup['id']))
        self.assertEqual((sup['fields']['status'], sup['fields']['promoted_to'], sup['fields']['resolution']), ('OnHold', ini['id'], 'promoted'))
        with self.assertRaises(StoreError):
            self.s.item_action('escalate', sup['id'])  # already promoted
        story = self.s.create('story', 'Arreglarlo', {'project': 'ECD', 'related_to': ini['id'], **READY}, READY_BODY)
        self.s.update(ini['id'], {'objective': 'the broken thing works again', 'size': 'S', 'regime': 'standard',
                                  'premise': 'verified',  # the readiness gate, met
                                  'premise_verified': f'{date.today().isoformat()} @ abc123', 'status': 'ToDo'})
        for status in ('ToDo', 'InProgress', 'Review', 'Done'):  # the initiative follows its only story
            self.s.update(story['id'], {'status': status})
        self.assertEqual(self.s.read(ini['id'])['fields']['status'], 'Review')  # the rule stops here: closing is a decision
        self.assertEqual(self.s.read(sup['id'])['fields']['status'], 'OnHold')  # so what waited on it still waits
        self.s.update(ini['id'], {'status': 'Done'})  # and closes when the owner gives the initiative for done
        self.assertEqual(self.s.read(sup['id'])['fields']['status'], 'Done')
        log = fm.parse(fm.split(read(self.root, self.s.read(sup['id'])['path']))[0])['status_log']
        self.assertEqual(log[-1]['by'], 'rule')

    def test_escalate_makes_a_hotfix_with_its_own_gates(self):
        sup = self.s.create('support', 'Caída', {'project': 'ECD'})
        hfx = self.s.item_action('escalate', sup['id'])['created']
        self.assertEqual((hfx['id'], hfx['fields']['status'], hfx['fields']['related_to']), ('ECD-HFX-001', 'ToDo', sup['id']))
        with self.assertRaises(StoreError):
            self.s.update(hfx['id'], {'status': 'InProgress'})  # no rollback plan
        self.s.update(hfx['id'], {'rollback_plan': 'revert the deploy', 'status': 'InProgress'})
        self.s.update(hfx['id'], {'status': 'Review'})
        with self.assertRaises(StoreError):
            self.s.update(hfx['id'], {'status': 'Done'})  # no post-mortem
        err = self.s.create('error', 'Caída del worker', {'project': 'ECD', 'related_to': hfx['id']})
        self.s.update(hfx['id'], {'postmortem': err['id'], 'status': 'Done'})
        self.assertEqual(self.s.read(sup['id'])['fields']['status'], 'Done')
        self.assertIn('[[ECD-ERR-001 Caída del worker]]', read(self.root, self.s.read(hfx['id'])['path']))

    def test_a_serial_project_runs_one_thing_at_a_time(self):
        note = os.path.join(self.root, self.hb['path'])
        with open(note, encoding='utf-8') as f:
            text = f.read()
        with open(note, 'w', encoding='utf-8') as f:
            f.write(fm.patch(text, {'execution_mode': 'serial'}))
        a = self.s.create('support', 'A', {'project': 'HB'})
        b = self.s.create('support', 'B', {'project': 'HB'})
        self.s.update(a['id'], {'status': 'InProgress'})
        with self.assertRaises(StoreError) as cm:
            self.s.update(b['id'], {'status': 'InProgress'})
        self.assertIn(a['id'], str(cm.exception))

    def test_a_project_s_settings_are_edited_from_its_card(self):
        f = self.s.update(self.hb['key'], {'execution_mode': 'serial', 'repo': ' ~/github/hb ', 'managed_by': '~/github/hb/.claude',
                                           'support_due_days': {'C1': '1', 'C2': 3, 'C3': ''}})['fields']
        self.assertEqual((f['execution_mode'], f['repo'], f['managed_by']), ('serial', '~/github/hb', '~/github/hb/.claude'))
        self.assertEqual(f['support_due_days'], {'C1': 1, 'C2': 3, 'C3': 30})  # numbers; a blank one is its default
        for bad in ({'execution_mode': 'fast'}, {'support_due_days': {'C2': 'soon'}},
                    {'support_due_days': {'C2': -1}}, {'support_due_days': {'C9': 1}}):
            with self.subTest(bad), self.assertRaises(StoreError):
                self.s.update(self.hb['key'], bad)

    def test_a_new_project_keeps_what_the_create_form_filled_in(self):
        p = self.s.create('project', 'Ops', {
            'project_key': 'OPS', 'project_kind': 'product', 'execution_mode': 'serial',
            'support_due_days': {'C1': '1', 'C2': '', 'C3': 10}, 'repo': ' ~/github/ops ', 'managed_by': '~/github/ops/.claude',
            'session_name': 'ops-main', 'labels': ['infra'], 'url': 'ops.example.com', 'url_label': 'Wiki'})
        f = p['fields']
        self.assertEqual((f['project_key'], f['project_kind'], f['execution_mode'], f['repo'], f['managed_by']),
                         ('OPS', 'product', 'serial', '~/github/ops', '~/github/ops/.claude'))
        self.assertEqual(f['support_due_days'], {'C1': 1, 'C2': 7, 'C3': 10})  # a blank one is its default
        self.assertEqual((f['session_name'], f['labels']), ('ops-main', ['infra']))
        self.assertEqual((f['url'], f['url_label']), ('https://ops.example.com', 'Wiki'))
        self.assertTrue(self.s.check()['ok'], self.s.check())
        with self.assertRaises(StoreError):  # checked as an edit of its settings is
            self.s.create('project', 'Bad', {'project_key': 'BAD', 'execution_mode': 'fast'})
        self.assertFalse(os.path.exists(os.path.join(self.root, 'Bad')))  # refused before anything is written

    def test_claude_starts_in_the_project_s_local_path(self):
        repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(os.rmdir, repo)
        self.s.update(self.hb['key'], {'local_path': repo})
        ini = self.s.create('initiative', 'Curación', {'initiative_kind': 'product', 'project': 'HB'})
        task = self.s.create('task', 'Revisar', {'project': 'HB', 'related_to': ini['key']})
        loose = self.s.create('task', 'Suelta', {})
        self.assertEqual(self.s.claude_cwd(ini['key']), {'path': repo, 'source': 'parent', 'from_id': self.hb['id']})
        self.assertEqual(self.s.claude_cwd(task['key'])['path'], repo)  # through its initiative, then the project
        self.assertEqual(self.s.claude_cwd(self.hb['key'])['source'], 'item')
        self.assertEqual(self.s.claude_cwd(loose['key'])['source'], 'home')  # no project: nothing to inherit
        self.assertEqual(self.s.claude_cwd(self.s.create('support', 'Otro', {'project': 'ECD'})['key'])['source'], 'home')

    def test_a_type_s_folder_comes_with_its_first_ticket(self):
        hotfixes = os.path.join(self.root, 'Acme Web', 'Hotfixes')
        self.assertFalse(os.path.exists(hotfixes))
        sup = self.s.create('support', 'Rota', {'project': 'ECD'})
        self.s.create('hotfix', 'Caída', {'project': 'ECD', 'related_to': sup['id']})
        self.assertTrue(os.path.isdir(hotfixes))
        self.assertTrue(self.s.check()['ok'], self.s.check())


class VaultTransitionsTest(TicketingBase):
    """STY-5352: a vault's allowed moves come from its own `.task-manager/transitions.json`, over rules.TRANSITIONS."""

    OWN = {'transitions': {'support': {'ToDo': ['InProgress', 'Backlog', 'Discarded', 'Review']}}}

    def own(self, cfg):
        write(self.root, '.task-manager/transitions.json', cfg if isinstance(cfg, str) else json.dumps(cfg))

    def support_in_todo(self, s=None):
        s = s or self.s
        sup = s.create('support', 'Algo', {'project': 'HB'})
        return s.update(sup['id'], {'status': 'ToDo'})

    def test_without_the_file_every_move_is_today_s(self):
        self.assertIs(self.s.vault_transitions(), rules.TRANSITIONS)
        sup = self.support_in_todo()
        with self.assertRaises(StoreError) as cm:
            self.s.update(sup['id'], {'status': 'Review'})
        self.assertIn('cannot go from ToDo to Review', str(cm.exception))
        self.assertEqual(self.s.status_config()['transitions_error'], '')

    def test_a_vault_s_own_move_passes_there_and_only_there(self):
        self.own(self.OWN)
        sup = self.support_in_todo()
        self.assertEqual(self.s.update(sup['id'], {'status': 'Review'})['fields']['status'], 'Review')
        # A row given replaces that row only: the rest of the support's table, and every other type's, stay.
        other = self.s.create('support', 'Otro', {'project': 'HB'})
        with self.assertRaises(StoreError):
            self.s.update(other['id'], {'status': 'Done'})  # Backlog → Done is still not a move
        self.assertEqual(self.s.vault_transitions()['story'], rules.TRANSITIONS['story'])
        # Another vault, with no file of its own, still refuses it.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for d in ROOT_FOLDERS:
            os.makedirs(os.path.join(tmp.name, d))
        write(tmp.name, '.task-manager/ids.json', '{}\n')
        s2 = Store(tmp.name, structure='ticketing', enforce_structure=True)
        s2.create('project', 'Internal Tools', {'project_key': 'HB', 'project_kind': 'system'})
        sup2 = self.support_in_todo(s2)
        with self.assertRaises(StoreError):
            s2.update(sup2['id'], {'status': 'Review'})

    def test_a_bad_file_is_set_aside_whole_with_its_reason(self):
        bad = {
            'not JSON': ('{"transitions": {', 'not valid'),
            'a status the type does not have': ({'transitions': {'support': {'ToDo': ['Review', 'Shipped']}}}, 'Shipped is not one of its statuses'),
            'a from status it does not have': ({'transitions': {'support': {'Limbo': ['Review']}}}, 'Limbo is not one of its statuses'),
            'a type with no statuses': ({'transitions': {'prompt': {'ToDo': ['Done']}}}, 'prompt has no statuses'),
            'a type the structure does not have': ({'transitions': {'ticket': {'ToDo': ['Done']}}}, 'ticket is not a type'),
            'a status a type with no table does not have': ({'transitions': {'error': {'open': ['Done']}}},
                                                            'Done is not one of its statuses (open, mitigated, resolved)'),
            'a key it does not know': ({'transitions': {}, 'gates': []}, 'gates is not a key it knows'),
            'a row that is not a list': ({'transitions': {'support': {'ToDo': 'Review'}}}, 'expected a list of statuses'),
        }
        for what, (cfg, says) in bad.items():
            with self.subTest(what):
                # A valid row next to the wrong one: none of it applies, so the file is never half applied.
                if isinstance(cfg, dict) and isinstance(cfg.get('transitions'), dict):
                    cfg = {**cfg, 'transitions': {'story': {'Backlog': ['Discarded']}, **cfg['transitions']}}
                self.own(cfg)
                self.assertIs(self.s.vault_transitions(), rules.TRANSITIONS)
                err = self.s.status_config()['transitions_error']
                self.assertIn('transitions.json is not valid', err)
                self.assertIn(says, err)
                self.assertIn('the default moves are used', err)
                sup = self.support_in_todo()
                with self.assertRaises(StoreError):
                    self.s.update(sup['id'], {'status': 'Review'})

    def test_an_edit_by_hand_counts_from_the_next_move(self):
        sup = self.support_in_todo()
        with self.assertRaises(StoreError):
            self.s.update(sup['id'], {'status': 'Review'})
        self.own(self.OWN)  # the same Store, as the server's: no restart
        self.assertEqual(self.s.update(sup['id'], {'status': 'Review'})['fields']['status'], 'Review')
        os.remove(os.path.join(self.root, '.task-manager', 'transitions.json'))
        self.assertIs(self.s.vault_transitions(), rules.TRANSITIONS)

    def test_the_owner_still_moves_freely(self):
        self.own({'transitions': {'support': {'Backlog': []}}})  # an agent's support goes nowhere from Backlog here
        sup = self.s.create('support', 'Algo', {'project': 'HB'})
        with self.assertRaises(StoreError):
            self.s.update(sup['id'], {'status': 'ToDo'})
        self.assertEqual(self.s.update(sup['id'], {'status': 'ToDo'}, by='owner')['fields']['status'], 'ToDo')

    def test_a_type_with_statuses_and_no_table_moves_freely_until_its_vault_gives_it_one(self):
        """SUP-5317: the guard asks the vault's table (moves_of), not the factory's; any type with statuses takes rows."""
        err = self.s.create('error', 'Worker down', {'project': 'ECD'})
        task = self.s.create('task', 'Cache the deps', {'project': 'HB'})
        self.assertNotIn('error', rules.TRANSITIONS)
        # No file: an error and a task go anywhere, as before.
        self.assertEqual(self.s.update(err['id'], {'status': 'resolved'})['fields']['status'], 'resolved')
        self.s.update(err['id'], {'status': 'open'})
        self.own({'transitions': {'error': {'open': ['mitigated'], 'mitigated': ['resolved', 'open']}}})
        self.assertEqual(self.s.vault_transitions()['error'], {'open': {'mitigated'}, 'mitigated': {'resolved', 'open'}})
        self.assertEqual(self.s.status_config()['transitions_error'], '')
        with self.assertRaises(StoreError) as cm:
            self.s.update(err['id'], {'status': 'resolved'})  # an agent's error is mitigated before it is resolved here
        self.assertIn('cannot go from open to resolved (from open: mitigated)', str(cm.exception))
        self.assertEqual(self.s.update(err['id'], {'status': 'mitigated'})['fields']['status'], 'mitigated')
        self.assertEqual(self.s.update(err['id'], {'status': 'resolved'})['fields']['status'], 'resolved')
        with self.assertRaises(StoreError):  # a status it gives no row: nowhere
            self.s.update(err['id'], {'status': 'open'})
        self.assertEqual(self.s.update(err['id'], {'status': 'open'}, by='owner')['fields']['status'], 'open')
        # A type it gives no rows still moves freely.
        self.assertEqual(self.s.update(task['id'], {'status': 'Done'})['fields']['status'], 'Done')

    def test_a_project_s_moves_from_its_vault_bind_an_agent_and_its_discard_gate_stays(self):
        """A project has no factory table (a place, not a bet), and returns early in on_update: a vault's rows for it
        must not be accepted and then never applied."""
        self.own({'transitions': {'project': {'Backlog': ['ToDo', 'Discarded']}}})
        with self.assertRaises(StoreError) as cm:
            self.s.update(self.hb['key'], {'status': 'Done'})
        self.assertIn('a project cannot go from Backlog to Done', str(cm.exception))
        with self.assertRaises(StoreError) as cm:
            self.s.update(self.hb['key'], {'status': 'Discarded'})
        self.assertIn('discard reason', str(cm.exception))
        self.assertEqual(self.s.update(self.hb['key'], {'status': 'Discarded', 'discard_reason': 'merged'})['fields']['status'],
                         'Discarded')
        os.remove(os.path.join(self.root, '.task-manager', 'transitions.json'))
        self.assertEqual(self.s.update(self.ecd['key'], {'status': 'Done'})['fields']['status'], 'Done')  # no rows: free

    def test_a_goal_walks_its_cycle(self):
        """SUP-5317: the goal's factory table, the shape of its cycle; and its discard asks for no reason it has no
        field for (nor a prd's)."""
        self.assertEqual(rules.TRANSITIONS['goal'], {'ToDo': {'InProgress', 'Discarded'}, 'InProgress': {'Done', 'Discarded', 'ToDo'},
                                                     'Done': {'InProgress'}, 'Discarded': {'ToDo'}})
        goal = self.s.create('goal', 'Ship faster', {})
        self.assertEqual(goal['fields']['status'], 'ToDo')
        for to in ('InProgress', 'ToDo', 'InProgress', 'Done', 'InProgress', 'Discarded', 'ToDo'):
            self.assertEqual(self.s.update(goal['key'], {'status': to})['fields']['status'], to)
        with self.assertRaises(StoreError):
            self.s.update(goal['key'], {'status': 'Done'})
        self.assertNotIn('discard_reason', self.s.structure.allowed_fields('goal'))
        prd = self.s.create('prd', 'Vision', {'project': 'ECD'})
        self.assertNotIn('discard_reason', self.s.structure.allowed_fields('prd'))
        self.assertEqual(self.s.update(prd['key'], {'status': 'Discarded'})['fields']['status'], 'Discarded')
        # A type that keeps the field still asks for it.
        sup = self.s.create('support', 'Algo', {'project': 'HB'})
        with self.assertRaises(StoreError) as cm:
            self.s.update(sup['id'], {'status': 'Discarded'})
        self.assertIn('discard reason', str(cm.exception))
        # A goal whose note says no status is in its first one, ToDo (not Backlog, which a goal does not have).
        bare = self.s.create('goal', 'Hire', {})
        path = os.path.join(self.root, bare['path'])
        with open(path, encoding='utf-8') as f:
            text = f.read()
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text.replace('\nstatus_goal: ToDo', ''))
        self.assertEqual(self.s.update(bare['key'], {'status': 'InProgress'})['fields']['status'], 'InProgress')
        # A goal the vault gives rows of its own: they replace the factory's, as any other type's.
        self.own({'transitions': {'goal': {'ToDo': ['InProgress', 'Discarded', 'Done']}}})
        self.assertEqual(self.s.update(goal['key'], {'status': 'Done'})['fields']['status'], 'Done')


class StartingWorkTest(unittest.TestCase):
    """The gate's condition on its own (rules.starting_work): which moves begin work and so ask for readiness."""

    def test_every_way_into_work_asks_and_a_status_that_passed_does_not(self):
        for new in rules.WORK:
            for old in ('Backlog', 'OnHold', 'Discarded'):
                self.assertTrue(rules.starting_work(old, new), (old, new))
            for old in rules.PASSED:  # ToDo, InProgress, Review, Done: it was asked on the way in
                self.assertFalse(rules.starting_work(old, new), (old, new))
        for new in ('Backlog', 'OnHold', 'Done', 'Discarded'):  # no work starts there
            self.assertFalse(rules.starting_work('Backlog', new), new)


class StoryTest(TicketingBase):
    """Stories deliver an initiative: it starts with the first, closes with the last, and a serial project counts them."""

    def ready_initiative(self, project='ECD', stories=1):
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': project})
        made = [self.s.create('story', f'Story {n}', {'project': project, 'related_to': ini['id'], **READY}, READY_BODY)
                for n in range(stories)]
        self.s.update(ini['id'], {'objective': 'checkout takes a card end to end',
                                  'premise': 'verified', 'premise_verified': f'{date.today().isoformat()} @ abc123',
                                  'status': 'ToDo'})
        return ini, made

    def status(self, key):
        return self.s.read(key)['fields']['status']

    def test_a_plan_is_made_under_its_item_and_moved_never_let_go_the_rest_may_hang_from_nothing(self):
        ini, (story,) = self.ready_initiative()
        sup = self.s.create('support', 'Broken', {'project': 'ECD'})
        with self.assertRaises(StoreError) as cm:
            self.s.create('plan', 'Loose', {'project': 'ECD'})
        self.assertEqual(cm.exception.status, 400)
        self.assertIn('hangs from an initiative, a story or a support', str(cm.exception))
        for kind in ('story', 'prd', 'hotfix'):  # in their project, hanging from nothing
            loose = self.s.create(kind, 'Loose', {'project': 'ECD'})
            self.assertEqual((loose['fields']['project'], loose['fields']['related_to']), ('ECD', None), kind)
        fix = self.s.create('hotfix', 'Patch', {'project': 'ECD', 'related_to': sup['id']})
        plan = self.s.create('plan', 'Steps', {'related_to': story['id']})
        for key in (story['id'], fix['id']):  # let go of what it hangs from: it stays in its project
            now = self.s.update(key, {'related_to': None})
            self.assertEqual((now['fields']['related_to'], now['fields']['project']), (None, 'ECD'))
        with self.assertRaises(StoreError) as cm:
            self.s.update(plan['key'], {'related_to': None})
        self.assertIn('pick another one instead of none', str(cm.exception))
        other = self.s.create('initiative', 'Payments', {'initiative_kind': 'product', 'project': 'ECD'})
        self.assertEqual(self.s.update(story['id'], {'related_to': other['id']})['fields']['related_to'], other['id'])
        self.assertTrue(self.s.check()['ok'], self.s.check())

    def test_a_story_is_a_file_of_its_project_linked_to_its_initiative(self):
        ini, (story,) = self.ready_initiative()
        self.assertEqual((story['id'], story['fields']['related_to']), ('ECD-STY-001', ini['id']))
        text = read(self.root, story['path'])
        self.assertTrue(story['path'].startswith('Acme Web/Stories/ECD-STY-001 '), story['path'])
        self.assertIn('initiative: "[[ECD-INI-001 Checkout]]"', text)
        self.assertIn('## Acceptance criteria', text)
        self.assertNotRegex(read(self.root, ini['path']), r'(?m)^kind:')  # no more umbrella / slice (its initiative_kind is another key)

    def test_a_story_is_ready_with_its_initiative_approved_a_scenario_and_its_spec_impact(self):
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD'})
        story = self.s.create('story', 'Pay', {'project': 'ECD', 'related_to': ini['id']})  # the template, untouched
        with self.assertRaises(StoreError) as cm:
            self.s.update(story['id'], {'status': 'ToDo'})
        for missing in ('initiative approved (ECD-INI-001 is in Backlog)', 'a written acceptance scenario', 'its spec impact'):
            self.assertIn(missing, str(cm.exception))
        self.s.update(ini['id'], {'objective': 'checkout takes a card end to end', 'premise': 'verified',
                                  'premise_verified': f'{date.today().isoformat()} @ abc123', 'status': 'ToDo'})
        self.s.update(story['id'], {'spec_impact': 'none: a test'}, body=READY_BODY.replace('the cart goes to checkout', '…'))
        with self.assertRaises(StoreError) as cm:
            self.s.update(story['id'], {'status': 'ToDo'})
        self.assertIn('a written acceptance scenario', str(cm.exception))  # "- **WHEN** …" is the template's, not one written
        self.s.update(story['id'], {}, body=READY_BODY)
        self.assertEqual(self.s.update(story['id'], {'status': 'ToDo'})['fields']['status'], 'ToDo')
        loose = self.s.create('story', 'Loose', {'project': 'ECD', **READY}, READY_BODY)  # made with no initiative…
        with self.assertRaises(StoreError) as cm:  # …it is ready only once it has one
            self.s.update(loose['id'], {'status': 'ToDo'})
        self.assertIn('only with its initiative', str(cm.exception))

    def test_a_story_does_not_start_under_an_initiative_that_is_only_paused(self):
        """SUP-392's shape one level down: "its initiative approved" was written as "not Backlog, not Discarded", so
        moving the initiative to OnHold was enough for its stories to start under one never approved."""
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD'})
        story = self.s.create('story', 'Pay', {'project': 'ECD', 'related_to': ini['id'], **READY}, READY_BODY)
        self.s.update(ini['id'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'any reason at all', 'resume_when': 'it is unblocked'}})
        with self.assertRaises(StoreError) as cm:
            self.s.update(story['id'], {'status': 'ToDo'})
        self.assertIn('a story is ready (ToDo) only with its initiative approved (ECD-INI-001 is in OnHold)', str(cm.exception))
        self.s.update(story['id'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'its initiative is paused', 'resume_when': 'it is unblocked'}})
        for status in ('ToDo', 'InProgress'):  # and not out of its own pause either
            with self.assertRaises(StoreError) as cm:
                self.s.update(story['id'], {'status': status})
            self.assertIn(f'a story is ready ({status}) only with its initiative approved', str(cm.exception))
        self.s.update(ini['id'], {'objective': 'checkout takes a card end to end', 'premise': 'verified',
                                  'premise_verified': f'{date.today().isoformat()} @ abc123',
                                  'status': 'ToDo'})  # approved at last: its story starts
        self.assertEqual(self.s.update(story['id'], {'status': 'ToDo'})['fields']['status'], 'ToDo')
        self.s.update(story['id'], {'status': 'InProgress'})
        self.s.update(story['id'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'waiting on review', 'resume_when': 'it is unblocked'}})
        self.assertEqual(self.s.update(story['id'], {'status': 'InProgress'})['fields']['status'], 'InProgress')

    def test_the_initiative_follows_its_stories(self):
        ini, (a, b) = self.ready_initiative(stories=2)
        self.s.update(a['id'], {'status': 'ToDo'})
        self.s.update(a['id'], {'status': 'InProgress'})
        self.assertEqual(self.status(ini['id']), 'InProgress')  # the first story started it
        with self.assertRaises(StoreError) as cm:
            self.s.update(ini['id'], {'status': 'Review'})
        self.assertIn(a['id'], str(cm.exception))  # not by hand while a story is open
        for st in ('Review', 'Done'):
            self.s.update(a['id'], {'status': st})
        self.assertEqual(self.status(ini['id']), 'InProgress')  # b is still open
        self.s.update(b['id'], {'status': 'Discarded', 'discard_reason': 'not needed after a'})
        self.assertEqual(self.status(ini['id']), 'Review')  # the last one closed and one was done: it waits for the owner
        log = fm.parse(fm.split(read(self.root, self.s.read(ini['id'])['path']))[0])['status_log']
        self.assertEqual([(e['to'], e['by']) for e in log[-2:]], [('4. InProgress', 'rule'), ('5. Review', 'rule')])
        self.assertEqual(self.s.update(ini['id'], {'status': 'Done'})['fields']['status'], 'Done')  # closing is a decision

    def test_every_story_discarded_leaves_the_initiative_to_its_owner(self):
        ini, (a,) = self.ready_initiative()
        self.s.update(a['id'], {'status': 'Discarded', 'discard_reason': 'wrong idea'})
        self.assertEqual(self.status(ini['id']), 'ToDo')

    def test_a_serial_project_counts_stories_not_the_initiative(self):
        note = os.path.join(self.root, self.ecd['path'])
        with open(note, encoding='utf-8') as f:
            text = f.read()
        with open(note, 'w', encoding='utf-8') as f:
            f.write(fm.patch(text, {'execution_mode': 'serial'}))
        ini, (a, b) = self.ready_initiative(stories=2)
        for story in (a, b):
            self.s.update(story['id'], {'status': 'ToDo'})
        self.s.update(a['id'], {'status': 'InProgress'})  # its initiative goes InProgress too, and is not "busy"
        with self.assertRaises(StoreError) as cm:
            self.s.update(b['id'], {'status': 'InProgress'})
        self.assertIn(a['id'], str(cm.exception))
        self.s.update(a['id'], {'status': 'Review'})
        self.s.update(b['id'], {'status': 'InProgress'})

    def test_a_project_without_a_stories_folder_still_checks(self):
        stories = os.path.join(self.root, 'Acme Web', 'Stories')
        self.assertFalse(os.path.isdir(stories))  # a new project has none
        self.assertTrue(self.s.check()['ok'], self.s.check())
        self.ready_initiative()  # its first story makes it
        self.assertTrue(os.path.isdir(stories))

    def test_a_prd_s_old_umbrella_is_still_read_and_cleared_when_relinked(self):
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD'})
        write(self.root, 'Acme Web/PRDs/ECD-PRD-001 Old.md',
              '---\nfileClass: Ticket PRD\nid: "ECD-PRD-001"\nproject: "[[00 Acme Web]]"\nstatus_ticket: "1. Backlog"\n'
              'umbrella: "[[ECD-INI-001 Checkout]]"\n---\n\n# Old\n')
        self.assertEqual(self.s.read('ECD-PRD-001')['fields']['related_to'], ini['id'])
        other = self.s.create('initiative', 'Payments', {'initiative_kind': 'product', 'project': 'ECD'})
        self.s.update('ECD-PRD-001', {'related_to': other['id']})
        raw = fm.parse(fm.split(read(self.root, 'Acme Web/PRDs/ECD-PRD-001 Old.md'))[0])
        self.assertEqual(raw['umbrella'], '')
        self.assertIn(other['id'], raw['initiative'])
        self.assertEqual(self.s.read('ECD-PRD-001')['fields']['related_to'], other['id'])
        loose = self.s.update('ECD-PRD-001', {'related_to': None})  # let go: in its project, hanging from nothing
        self.assertEqual((loose['fields']['related_to'], loose['fields']['project'], loose['path']),
                         (None, 'ECD', 'Acme Web/PRDs/ECD-PRD-001 Old.md'))
        self.assertEqual(fm.parse(fm.split(read(self.root, loose['path']))[0])['initiative'], '')


VALID_SPEC = ('## Purpose\n\nPay.\n\n## Requirements\n\n### Requirement: Cart is kept\nThe system SHALL keep the cart.\n\n'
              '#### Scenario: Leaving\n- **WHEN** the shopper leaves before paying\n- **THEN** the cart is there on return\n')


class SpecTest(TicketingBase):
    """A spec is a ticket of its project with statuses of its own, active only with valid requirements."""

    def test_a_spec_is_a_file_of_its_project_with_its_own_statuses(self):
        spec = self.s.create('spec', 'Checkout', {'project': 'ECD', 'capability': 'checkout'})
        self.assertEqual((spec['id'], spec['fields']['status']), ('ECD-SPEC-001', 'draft'))
        self.assertTrue(spec['path'].startswith('Acme Web/Specs/ECD-SPEC-001 '), spec['path'])
        raw = fm.parse(fm.split(read(self.root, spec['path']))[0])
        self.assertEqual((raw['status_spec'], raw['capability']), ('draft', 'checkout'))  # not "1. Backlog"

    def test_it_is_active_only_with_valid_requirements(self):
        spec = self.s.create('spec', 'Checkout', {'project': 'ECD'})  # the template's placeholders
        with self.assertRaises(StoreError) as cm:
            self.s.update(spec['id'], {'status': 'active'})
        self.assertIn('valid requirements', str(cm.exception))
        self.s.update(spec['id'], {}, body=VALID_SPEC)
        self.assertEqual(self.s.update(spec['id'], {'status': 'active'})['fields']['status'], 'active')
        self.assertEqual(self.s.update(spec['id'], {'status': 'retired'})['fields']['completed_at'] is not None, True)

    def test_a_story_s_ship_writes_its_sync_and_its_stories(self):
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD'})
        story = self.s.create('story', 'Pay', {'project': 'ECD', 'related_to': ini['id']})
        spec = self.s.create('spec', 'Checkout', {'project': 'ECD'}, VALID_SPEC)
        out = self.s.update(spec['id'], {'stories': [story['id']], 'synced_sha': 'abc1234', 'synced_date': '2026-10-20'})['fields']
        self.assertEqual((out['stories'], out['synced_sha']), ([story['id']], 'abc1234'))
        self.assertIn('stories: ["[[ECD-STY-001 Pay]]"]', read(self.root, spec['path']))

    def test_a_project_without_a_specs_folder_still_checks(self):
        self.assertFalse(os.path.isdir(os.path.join(self.root, 'Acme Web', 'Specs')))
        self.assertTrue(self.s.check()['ok'], self.s.check())


class SpecTextTest(unittest.TestCase):
    """specs.problems: what keeps a spec's text from being valid."""

    def test_a_valid_spec_has_no_problems(self):
        self.assertEqual(specs.problems(VALID_SPEC), [])

    def test_what_is_missing_is_named(self):
        self.assertEqual(specs.problems('## Purpose\n'), ['no "## Requirements" section'])
        self.assertEqual(specs.problems('## Requirements\n\nNothing yet.\n'), ['no requirement under "## Requirements"'])
        wrong = specs.problems('## Requirements\n### Requirement: Kept\nThe cart is kept.\n'
                               '#### Scenario: Leaving\n- **WHEN** …\n- **THEN** it is there\n'
                               '### Requirement: Paid\nThe system MUST charge once.\n## Notes\n#### Scenario: not here\n')
        self.assertEqual(wrong, ['scenario "Leaving" of "Kept" has no written WHEN', 'requirement "Kept" says no SHALL or MUST',
                                 'requirement "Paid" has no scenario'])  # the scenario under ## Notes is not the spec's


class StructureTest(unittest.TestCase):
    def test_every_structure_answers_its_public_part(self):
        # What GET /api/structure sends: it must serialize (an error's own statuses once made it a 400).
        import json
        from tm.structures import REGISTRY
        for sid, s in REGISTRY.items():
            with self.subTest(sid):
                out = json.loads(json.dumps(s.public()))
                self.assertEqual(out['id'], sid)
        err = next(t for t in REGISTRY['ticketing'].public()['types'] if t['name'] == 'error')
        self.assertEqual((err['statuses'], err['closed']), (['open', 'mitigated', 'resolved'], ['resolved']))

    def test_lists_group_by_project_and_by_the_initiative_they_can_reach(self):
        from tm.structures import REGISTRY
        types = {t['name']: t for t in REGISTRY['ticketing'].public()['types']}

        def reaches_initiative(name, seen=()):
            # Up what it may hang from: a note → a task → an initiative. An initiative's own parent is its umbrella.
            return any(p == 'initiative' or (p not in seen and reaches_initiative(p, (*seen, name)))
                       for p in types[name]['parents'])
        for name, t in types.items():
            if not t['list'] or 'project' not in t['list']['columns']:
                continue
            with self.subTest(name):
                groups = t['list'].get('group_by', [])
                self.assertIn('project', groups)
                self.assertEqual('initiative' in groups, name != 'initiative' and reaches_initiative(name))


    def test_the_activity_list_leads_with_where_it_came_from_and_its_priority(self):
        from tm.structures import REGISTRY
        for sid, columns in {
            'ticketing': ['id', 'subject', 'source', 'from', 'priority', 'labels', 'date', 'time', 'related:Parent', 'project',
                          'initiative', 'resolved', 'updated', 'created'],
            'folders': ['id', 'subject', 'source', 'from', 'priority', 'labels', 'date', 'time', 'parent:Parent', 'resolved',
                       'updated', 'created'],
        }.items():
            with self.subTest(sid):
                types = {t['name']: t for t in REGISTRY[sid].public()['types']}
                act = types['activity']
                self.assertEqual(act['list']['columns'], columns)
                self.assertTrue({'priority', 'priority_reason', 'date', 'time'} <= set(act['fields']))
                meeting = types['meeting']['list']['columns']  # a meeting's time, right after its date
                self.assertEqual(meeting[meeting.index('date') + 1], 'time')
                self.assertFalse(act['plannable'])


class ActivityPriorityTest(TicketingBase):
    def test_an_activity_takes_a_priority_and_its_reason_in_its_file(self):
        a = self.s.create('activity', 'Mail from Ana', {'source': 'Slack', 'from': ['Ana']})
        self.assertEqual(a['fields']['priority'], 'P2')  # the structure's default
        f = self.s.update(a['key'], {'priority': 'P0', 'priority_reason': ' the client waits '})['fields']
        self.assertEqual((f['priority'], f['priority_reason']), ('P0', 'the client waits'))
        text = read(self.root, self.s.read(a['key'])['path'])
        self.assertIn('priority: P0', text)
        self.assertIn('priority_reason: "the client waits"', text)
        self.assertLess(text.index('from:'), text.index('priority:'))  # the template's place: right after who sent it
        with self.assertRaises(StoreError):
            self.s.update(a['key'], {'priority': 'Urgent'})


class WikilinksTest(unittest.TestCase):
    def test_targets_and_rewrites(self):
        self.assertEqual(wikilinks.target('[[HB-SUP-1 X|alias]]'), 'HB-SUP-1 X')
        self.assertEqual(wikilinks.target('"[[HB-SUP-1 X#h]]"'.strip('"')), 'HB-SUP-1 X')
        self.assertIsNone(wikilinks.target('direct'))
        text = '[[A]] [[A|x]] [[A#h]] [[A B]] [[AB]]'
        self.assertEqual(wikilinks.rewrite(text, 'A', 'Z'), '[[Z]] [[Z|x]] [[Z#h]] [[A B]] [[AB]]')


class FavouritesTest(TicketingBase):
    """An initiative is a favourite unless its file says `sidebar: false` (favourites.js reads `!== false`), so no way
    of making one may leave the key out: the template carries it and `_create_coded` writes it whatever it is given."""

    def says_not_a_favourite(self, it):
        """The key is on its line on disk (with the template's comment after it, as every key there) and reads false."""
        lines = read(self.root, it['path']).split('\n')
        self.assertTrue(any(l.startswith('sidebar: false') for l in lines), [l for l in lines if 'sidebar' in l])
        self.assertIs(self.s.read(it['path'])['fields']['sidebar'], False)

    def test_a_new_initiative_says_it_is_not_a_favourite(self):
        # The codec writes only the keys it is given; a file without `sidebar` would read as a favourite
        self.says_not_a_favourite(self.s.create('initiative', 'New one', {'initiative_kind': 'product', 'project': 'HB'}))
        starred = self.s.create('initiative', 'Starred', {'initiative_kind': 'product', 'project': 'HB', 'sidebar': True})
        self.assertIs(starred['fields']['sidebar'], True)
        self.assertTrue(any(l.startswith('sidebar: true') for l in read(self.root, starred['path']).split('\n')))

    def test_an_inbox_item_converted_into_an_initiative_is_not_a_favourite_either(self):
        # Conversion never goes through `create`: the key is written in `_create_coded`, which both go through.
        inb = self.s.create('inbox', 'Rethink pricing', {}, body='Ask Ana first.')
        self.says_not_a_favourite(self.s.convert(inb['key'], 'initiative', {'project': 'HB'}))

    def test_a_project_says_it_too_although_it_needs_the_key_least(self):
        # A project is a favourite only with `sidebar: true`, so absence would do; its note has said false since
        # before this and keeps saying it (tests/test_project_template.py pins a project's keys).
        self.says_not_a_favourite(self.hb)


class ResponsibleTest(TicketingBase):
    """Who the work is handed to: one name of Contacts on a story, a task, a support ticket and a hotfix, written
    into the file under its own key and nothing else."""

    def test_it_is_written_as_one_key_and_read_back(self):
        task = self.s.create('task', 'Measure it', {'project': 'HB'})
        before = read(self.root, task['path'])
        out = self.s.update(task['key'], {'responsible': 'Sofia'})
        after = read(self.root, task['path'])
        self.assertEqual(out['fields']['responsible'], 'Sofia')
        self.assertEqual(self.changed_keys(before, after) - {'updated_date'}, {'responsible'})
        self.assertIn('\nresponsible: Sofia', after)
        self.assertEqual(self.s.read(task['key'])['fields']['responsible'], 'Sofia')

    def test_what_it_hangs_from_has_none(self):
        for t in ('initiative', 'prd', 'project', 'goal', 'note'):
            self.assertNotIn('responsible', self.s.structure.types[t].fields, t)
        for t in ('story', 'task', 'support', 'hotfix'):
            self.assertIn('responsible', self.s.structure.types[t].fields, t)

    def test_a_new_item_is_written_without_the_key(self):
        # Nobody is nobody: the codec writes only the keys it is given, and the templates do not name this one.
        task = self.s.create('task', 'Nobody yet', {'project': 'HB'})
        self.assertNotIn('responsible:', read(self.root, task['path']))
        self.assertIsNone(self.s.read(task['key'])['fields'].get('responsible'))


class ProjectStatusTest(TicketingBase):
    """A Projects project is the same container a Tasks project is: the shared project statuses, Planned · Start · Due,
    related to equals. Its status is `status_project`, the format's key, written as it is."""

    def test_a_project_takes_the_project_statuses_under_status_project(self):
        from tm.structures.traits import PROJECT_STATUSES
        self.assertEqual(tuple(self.s.structure.statuses_of('project')), PROJECT_STATUSES)
        before = read(self.root, self.ecd['path'])
        out = self.s.update(self.ecd['id'], {'status': 'InProgress', 'start': '2026-11-09', 'due': '2026-12-31'})
        after = read(self.root, out['path'])
        self.assertIn('\nstatus_project: InProgress', after)
        self.assertIn('\nstart: 2026-11-09', after)
        self.assertEqual(self.changed_keys(before, after) - {'updated_date'}, {'status_project', 'status_log', 'start', 'due'})  # status_log: the format's record of each move
        self.assertEqual(self.s.read(self.ecd['id'])['fields']['status'], 'InProgress')
        with self.assertRaises(StoreError):
            self.s.update(self.ecd['id'], {'status': 'Review'})  # a work item's, not a project's

    def test_a_project_can_be_related_and_planned(self):
        fields = self.s.structure.allowed_fields('project')
        self.assertIn('relations', fields)
        self.assertLessEqual({'plan_week', 'start', 'due'}, fields)
        self.assertTrue(self.s.structure.types['project'].plannable)
        out = self.s.update(self.ecd['id'], {'plan_week': '2026-W46'})
        self.assertEqual(self.s.read(out['id'])['fields']['plan_week'], '2026-W46')


class GoalTest(TicketingBase):
    """A goal (Goals/ at the vault's root) crosses projects: it hangs from nothing, has the basic statuses, closed by hand,
    and a plain-text description. A project, an initiative, a story or a task names it in its own `goal:`."""

    def test_a_goal_lives_at_the_root_with_its_own_statuses_and_description(self):
        self.assertEqual(tuple(self.s.structure.statuses_of('goal')), ('ToDo', 'InProgress', 'Done', 'Discarded'))
        goal = self.s.create('goal', 'Launch the new checkout', {'description': 'Pay on one page.\nDrop-off under 40%.', 'priority': 'P1'})
        self.assertEqual(goal['path'], f"Goals/{goal['ref']} Launch the new checkout.md")
        self.assertTrue(goal['ref'].startswith('GOL-'))
        text = read(self.root, goal['path'])
        self.assertIn('\nfileClass: Ticket Goal', text)
        self.assertIn("\nstatus_goal: ToDo", text)
        self.assertNotIn('project:', text)
        self.assertEqual(self.s.read(goal['key'])['fields']['description'], 'Pay on one page.\nDrop-off under 40%.')
        before = text
        with self.assertRaises(StoreError) as cm:  # SUP-5317: a goal is worked before it is met, for an agent
            self.s.update(goal['key'], {'status': 'Done'})
        self.assertIn('a goal cannot go from ToDo to Done', str(cm.exception))
        out = self.s.update(goal['key'], {'status': 'Done'}, by='owner')  # the owner moves freely
        self.assertEqual(self.changed_keys(before, read(self.root, out['path'])) - {'updated_date'}, {'status_goal', 'status_log'})
        self.assertTrue(out['fields']['completed_at'])
        with self.assertRaises(StoreError):
            self.s.update(goal['key'], {'status': 'Review'})  # a ticket's, not a goal's
        self.assertTrue(self.s.check()['ok'], self.s.check())

    def test_an_item_joins_a_goal_with_only_its_goal_keys_written(self):
        goal = self.s.create('goal', 'Ship faster', {})
        task = self.s.create('task', 'Cache the deps', {'project': 'HB'})
        before = read(self.root, task['path'])
        out = self.s.update(task['key'], {'goal': goal['key'], 'goal_order': 1})
        after = read(self.root, out['path'])
        self.assertIn(f'\ngoal: "[[{goal["ref"]} Ship faster]]"', after)  # a wikilink, as every link of the format
        self.assertEqual(self.changed_keys(before, after) - {'updated_date'}, {'goal', 'goal_order'})
        self.assertEqual((out['fields']['goal'], out['fields']['goal_order']), (goal['key'], 1))
        before = read(self.root, self.ecd['path'])
        out = self.s.update(self.ecd['id'], {'goal': goal['key'], 'goal_order': 2})  # a project too
        self.assertEqual(self.changed_keys(before, read(self.root, out['path'])) - {'updated_date'}, {'goal', 'goal_order'})
        with self.assertRaises(StoreError):
            self.s.update(task['key'], {'goal_order': 'first'})

    def test_deleting_a_goal_lets_its_items_go_and_a_restore_takes_them_back(self):
        goal = self.s.create('goal', 'Ship faster', {})
        ini = self.s.create('initiative', 'Faster deploys', {'initiative_kind': 'product', 'project': 'HB', 'goal': goal['key'], 'goal_order': 2})
        task = self.s.create('task', 'Cache the deps', {'goal': goal['key'], 'goal_order': 1})
        out = self.s.delete(goal['key'])
        self.assertEqual(out['unlinked'], 2)
        for it in (ini, task):
            self.assertFalse(self.s.read(it['key'])['fields'].get('goal'), it['key'])
        self.s.restore_trashed(out['trashed'])
        self.assertEqual([(self.s.read(it['key'])['fields']['goal'], self.s.read(it['key'])['fields']['goal_order']) for it in (ini, task)],
                         [(goal['key'], 2), (goal['key'], 1)])


class ProjectTrashTest(TicketingBase):
    """A project is its folder's note: deleted, restored and purged with its folder; a ticket goes back into its
    project's folder as it is called now. The vault never leaves its structure on the way."""

    def test_a_ticket_deleted_before_its_project_was_renamed_goes_back_into_its_new_folder(self):
        story = self.s.create('story', 'Pagar', {'project': 'ECD'})
        task = self.s.create('task', 'Revisar', {'project': 'ECD'})
        gone = [self.s.delete(it['id']) for it in (story, task)]
        self.s.update(self.ecd['key'], {'subject': 'R&D Lab'})
        for out in gone:
            self.s.restore_trashed(out['trashed'])
        self.assertEqual(self.s.read(story['id'])['path'], f"R&D Lab/Stories/{os.path.basename(story['path'])}")
        self.assertEqual([self.s.read(it['id'])['fields']['project'] for it in (story, task)], ['ECD', 'ECD'])
        self.assertIn('[[00 R&D Lab]]', read(self.root, self.s.read(task['id'])['path']))
        self.assertFalse(os.path.exists(os.path.join(self.root, 'Acme Web')))
        self.assertTrue(self.s.check()['ok'])

    def test_a_ticket_deleted_before_the_trash_kept_its_project_follows_the_link_the_rename_rewrote(self):
        task = self.s.create('task', 'Revisar', {'project': 'ECD'})
        out = self.s.delete(task['id'])
        meta = os.path.join(self.root, out['trashed'] + '.meta.json')
        with open(meta, encoding='utf-8') as f:
            kept = json.load(f)
        kept.pop('project')  # as a delete from before this wrote it
        with open(meta, 'w', encoding='utf-8') as f:
            json.dump(kept, f)
        self.s.update(self.ecd['key'], {'subject': 'R&D Lab'})
        self.assertIn('[[00 R&D Lab]]', read(self.root, out['trashed']))  # the trash's links follow a rename
        self.assertEqual(self.s.restore_trashed(out['trashed'])['fields']['project'], 'ECD')

    def test_deleting_a_project_takes_its_folder_and_a_restore_brings_it_all_back(self):
        story = self.s.create('story', 'Pagar', {'project': 'ECD'})
        task = self.s.create('task', 'Revisar', {'project': 'ECD'})
        sub = self.s.create('task', 'Probar', {'related_to': story['id']})
        out = self.s.delete(self.ecd['key'])
        self.assertEqual(out['holds'], 1)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'Acme Web')))
        self.assertTrue(self.s.check()['ok'])
        self.assertFalse(self.s.read(task['id'])['fields'].get('project'))
        self.assertFalse(self.s.read(sub['id'])['fields'].get('related_to'))
        with self.assertRaises(StoreError):
            self.s.read(story['id'])
        entry = next(e for e in self.s.trash() if e['type'] == 'project')
        self.assertEqual((entry['title'], entry['holds'], entry['original_path']), ('Acme Web', 1, 'Acme Web/00 Acme Web.md'))
        self.assertIn(story['id'], self.s._trashed_ids())  # its tickets' ids stay taken while it is in the trash
        self.s.restore_trashed(out['trashed'])
        self.assertTrue(self.s.check()['ok'])
        self.assertEqual(self.s.read(story['id'])['path'], story['path'])
        self.assertEqual(self.s.read(task['id'])['fields']['project'], 'ECD')
        self.assertEqual(self.s.read(sub['id'])['fields']['related_to'], story['id'])
        self.assertEqual(self.s.trash(), [])

    def test_a_ticket_of_a_deleted_project_waits_for_the_project(self):
        story = self.s.create('story', 'Pagar', {'project': 'ECD'})
        lone = self.s.delete(story['id'])
        project = self.s.delete(self.ecd['key'])
        with self.assertRaises(StoreError) as e:
            self.s.restore_trashed(lone['trashed'])
        self.assertEqual(e.exception.status, 409)
        self.assertTrue(self.s.check()['ok'])
        self.s.restore_trashed(project['trashed'])
        self.assertEqual(self.s.restore_trashed(lone['trashed'])['path'], story['path'])
        self.assertTrue(self.s.check()['ok'])

    def test_a_project_comes_back_only_while_its_name_and_key_are_free(self):
        out = self.s.delete(self.ecd['key'])
        other = self.s.create('project', 'Acme Web', {'project_key': 'ACM', 'project_kind': 'product'})
        with self.assertRaises(StoreError) as e:
            self.s.restore_trashed(out['trashed'])
        self.assertEqual(e.exception.status, 409)
        self.s.update(other['key'], {'subject': 'Acme Shop', 'project_key': 'ECD'})  # its key is not editable: still ACM
        self.assertTrue(self.s.check()['ok'])
        self.assertEqual(self.s.restore_trashed(out['trashed'])['path'], 'Acme Web/00 Acme Web.md')
        self.assertTrue(self.s.check()['ok'])

    def test_a_project_deleted_before_its_folder_went_with_it_is_put_right_by_its_restore(self):
        story = self.s.create('story', 'Pagar', {'project': 'ECD'})
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        lone = self.s.delete(task['id'])
        # What a delete did before: the note alone to the trash, the folder left behind, the vault out of its structure.
        trashed = '.task-manager/trash/20261101-120000-00 Acme Web.md'
        os.rename(os.path.join(self.root, self.ecd['path']), os.path.join(self.root, trashed))
        write(self.root, trashed + '.meta.json', json.dumps({'id': 'ECD', 'type': 'project', 'path': self.ecd['path'],
                                                             'deleted_at': '2026-11-01T12:00:00', 'children': []}))
        self.assertFalse(self.s.check()['ok'])
        entry = next(e for e in self.s.trash() if e['trashed'] == trashed)
        self.assertEqual((entry['title'], entry['id']), ('Acme Web', 'ECD'))
        with self.assertRaises(StoreError) as e:  # any other restore waits, as every item write on such a vault
            self.s.restore_trashed(lone['trashed'])
        self.assertEqual(e.exception.status, 409)
        self.s.restore_trashed(trashed)
        self.assertTrue(self.s.check()['ok'])
        self.assertEqual(self.s.read(story['id'])['fields']['project'], 'ECD')
        self.s.restore_trashed(lone['trashed'])

    def test_purging_a_deleted_project_purges_its_folder(self):
        self.s.create('story', 'Pagar', {'project': 'ECD'})
        out = self.s.delete(self.ecd['key'])
        self.s.purge(out['trashed'])
        self.assertEqual(os.listdir(os.path.join(self.root, '.task-manager', 'trash')), [])
        again = self.s.delete(self.hb['key'])
        self.s.empty_trash()
        self.assertFalse(os.path.exists(os.path.join(self.root, again['trashed'] + '.folder')))
        self.assertTrue(self.s.check()['ok'])


class RelationKindsTest(TicketingBase):
    """The relation kinds every structure has; here "Blocked by" is `depends_on`, which templates and devflow read."""

    def test_depends_on_is_blocked_by_seen_both_ways(self):
        ini = self.s.create('initiative', 'Pay', {'initiative_kind': 'product', 'project': 'ECD'})
        a = self.s.create('story', 'One', {'project': 'ECD', 'related_to': ini['id']})
        b = self.s.create('story', 'Two', {'project': 'ECD', 'related_to': ini['id'], 'depends_on': [a['id']]})
        a, b = self.s.read(a['id']), self.s.read(b['id'])
        self.assertEqual((self.s.relation_kind(b, a), self.s.relation_kind(a, b)), ('blocked', 'blocks'))
        self.assertEqual([i['id'] for i in self.s.related_of(a)], [b['id']])
        self.assertIn(f"{b['id']} · Two — Blocks", self.s.claude_prompt(a['id']))

    def test_any_other_kind_is_kept_in_relation_kinds_and_only_that_key_is_written(self):
        sup = self.s.create('support', 'Broken', {'project': 'ECD'})
        hfx = self.s.create('hotfix', 'Patch', {'project': 'ECD', 'related_to': sup['id']})
        before = read(self.root, sup['path'])
        out = self.s.update(sup['id'], {'relations': [hfx['id']], 'relation_kinds': {hfx['id']: 'precedes'}})
        self.assertEqual(out['fields']['relation_kinds'], {hfx['id']: 'precedes'})
        self.assertEqual(self.changed_keys(before, read(self.root, out['path'])) - {'updated_date'}, {'relations', 'relation_kinds'})
        self.assertEqual(self.s.relation_kind(self.s.read(hfx['id']), self.s.read(sup['id'])), 'follows')

    def test_a_project_has_watchers_and_docs_written_only_once_used(self):
        path = os.path.join(self.root, self.ecd['path'])
        self.assertNotIn('watchers', read(self.root, self.ecd['path']))
        self.assertNotIn('\ndocs:', read(self.root, self.ecd['path']))
        before = read(self.root, self.ecd['path'])
        out = self.s.update(self.ecd['path'], {'watchers': ['Ana']})
        self.assertEqual(out['fields']['watchers'], ['Ana'])
        self.assertEqual(self.changed_keys(before, read(self.root, self.ecd['path'])) - {'updated_date'}, {'watchers'})
        self.assertTrue(os.path.exists(path))

    def test_a_project_is_known_by_its_key_for_its_work_log_and_relations(self):
        prj = self.s.read('ECD')  # its key, as an id; its item key is still its note's path
        self.assertEqual((prj['id'], prj['key']), ('ECD', self.ecd['path']))
        self.s.log_work('ECD', 'dev', 'Planning', '2026-11-07', time='01:00')
        days = self.s.scan()[1]
        self.assertEqual([e['id'] for e in days['2026-11-07'][1]['entries']], ['ECD'])
        sup = self.s.create('support', 'Broken', {'project': 'ECD'})
        self.s.update(sup['id'], {'relations': ['ECD'], 'relation_kinds': {'ECD': 'follows'}})
        self.assertIn('relations: ["[[00 Acme Web]]"]', read(self.root, sup['path']))  # a wikilink to its note, read back as its key
        self.assertEqual(self.s.read(sup['id'])['fields']['relations'], ['ECD'])
        self.assertEqual(self.s.relation_kind(self.s.read('ECD'), self.s.read(sup['id'])), 'precedes')
        self.assertEqual([i['id'] for i in self.s.related_of(self.s.read('ECD'))], [sup['id']])
        self.assertTrue(self.s.check()['ok'])


if __name__ == '__main__':
    unittest.main()


class WatchersTicketingTest(TicketingBase):
    """TSK-051 in Ticketing: an initiative's and a task's `watchers`, written as a list of names, the rest of the file kept."""

    def test_watchers_round_trip_and_touch_only_their_key(self):
        for t in ('initiative', 'story', 'task'):
            self.assertIn('watchers', self.s.structure.allowed_fields(t), t)
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        path = os.path.join(self.root, task['path'])
        with open(path, encoding='utf-8') as f:
            before = f.read()
        self.s.update(task['key'], {'watchers': ['Ana', 'Ops']})
        with open(path, encoding='utf-8') as f:
            after = f.read()
        self.assertEqual(self.s.read(task['key'])['fields']['watchers'], ['Ana', 'Ops'])
        self.assertEqual(self.changed_keys(before, after) - {'updated_date'}, {'watchers'})


class PlanOrderTicketingTest(TicketingBase):
    """TSK-053 in Ticketing: `plan_order` is written as a number and touches only its key."""

    def test_plan_order_round_trips_and_touches_only_its_key(self):
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        path = os.path.join(self.root, task['path'])
        with open(path, encoding='utf-8') as f:
            before = f.read()
        self.s.update(task['key'], {'plan_order': 20})
        with open(path, encoding='utf-8') as f:
            after = f.read()
        self.assertEqual(self.s.read(task['key'])['fields']['plan_order'], 20)
        self.assertEqual(self.changed_keys(before, after) - {'updated_date'}, {'plan_order'})

    def test_week_column_touches_only_its_keys(self):
        task = self.s.create('task', 'Planificar', {'project': 'HB', 'plan_week': '2026-W44'})
        path = os.path.join(self.root, task['path'])
        with open(path, encoding='utf-8') as f:
            before = f.read()
        self.s.update(task['key'], {'week_list': 'waiting', 'week_order': 10, 'plan_month': '2026-11'})
        with open(path, encoding='utf-8') as f:
            after = f.read()
        fields = self.s.read(task['key'])['fields']
        self.assertEqual((fields['week_list'], fields['week_order'], fields['plan_month']), ('waiting', 10, '2026-11'))
        self.assertEqual(self.changed_keys(before, after) - {'updated_date'}, {'week_list', 'week_order', 'plan_month'})

class LinkWithoutSubjectTest(TicketingBase):
    """A link shared with no title of its own goes to the Inbox with no subject: `INB-<n>.md`, its link in `url`."""

    def test_an_inbox_link_with_no_subject(self):
        it = self.s.create('inbox', '', {'url': 'https://x.com/a/status/1?s=46'})
        self.assertTrue(it['path'].endswith(f"{it['ref']}.md"), it['path'])
        self.assertEqual(it['fields']['subject'], '')
        self.assertEqual(it['fields']['url'], 'https://x.com/a/status/1?s=46')
        self.assertEqual(it['title'], 'https://x.com/a/status/1?s=46')  # what the lists draw meanwhile
        self.assertTrue(self.s.check()['ok'])
        named = self.s.update(it['key'], {'subject': 'A thread'})
        self.assertTrue(named['path'].endswith(f"{it['ref']} A thread.md"), named['path'])

    def test_no_subject_and_no_link_is_still_refused(self):
        with self.assertRaises(StoreError):
            self.s.create('inbox', '', {})
        with self.assertRaises(StoreError):
            self.s.create('task', '  ', {'url': '  '})


class ListFieldGivenAStringTest(TicketingBase):
    """SUP-5291: a list field handed ONE bare string keeps that string, not its characters.

    `str` is iterable, so `list(v)` and `[f(x) for x in v]` took a string apart one character per element and never
    raised. SUP-5288 shut the CLI's own door; the Store stayed open, so the page, the server, a script and any future
    adapter wrote the same damage. Measured on the sample vault before the fix: `labels` on all 21 types that carry
    it, plus the two `kind='links'` props (`depends_on` on an initiative and a story, a spec's `stories`). The fields
    with a shape guard of their own were never exposed — `watchers`/`attendees` split a string on commas,
    `reminders`/`docs`/`links`/`attachments`/`relations` refuse one — which is why this names the three that were.
    """

    def tags_line(self, item):
        return next(l for l in read(self.root, item['path']).split('\n') if l.startswith('tags:'))

    def test_labels_given_a_string_is_one_label(self):
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        self.s.update(task['key'], {'labels': 'agentic-system'})
        self.assertEqual(self.s.read(task['key'])['fields']['labels'], ['agentic-system'])
        self.assertEqual(self.tags_line(task), 'tags: ["agentic-system"]')

    def test_labels_on_create_too(self):
        task = self.s.create('task', 'Crear', {'project': 'HB', 'labels': 'agentic-system'})
        self.assertEqual(self.s.read(task['key'])['fields']['labels'], ['agentic-system'])
        self.assertEqual(self.tags_line(task), 'tags: ["agentic-system"]')

    def test_a_link_list_given_a_string_is_one_link(self):
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD'})
        other = self.s.create('initiative', 'Billing', {'initiative_kind': 'product', 'project': 'ECD'})
        self.s.update(ini['key'], {'depends_on': other['key']})
        self.assertEqual(self.s.read(ini['key'])['fields']['depends_on'], [other['key']])
        line = next(l for l in read(self.root, ini['path']).split('\n') if l.startswith('depends_on:'))
        self.assertEqual(line.count('[['), 1, line)  # one wikilink, not one per character

    def test_a_spec_s_stories_given_a_string_is_one_story(self):
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD'})
        story = self.s.create('story', 'Pay in one page', {'project': 'ECD', 'related_to': ini['key']})
        spec = self.s.create('spec', 'Checkout', {'project': 'ECD'})
        self.s.update(spec['key'], {'stories': story['key']})
        self.assertEqual(self.s.read(spec['key'])['fields']['stories'], [story['key']])
        line = next(l for l in read(self.root, spec['path']).split('\n') if l.startswith('stories:'))
        self.assertEqual(line.count('[['), 1, line)

    def test_the_gate_holds_for_every_type_that_carries_the_field(self):
        """Not one type: the gate is the Store's value validator, so it holds for all of them at once. Asserted
        there rather than through `create` for each, because half the types need a parent or a project to be
        created at all and that is not what this is about."""
        from tm.store import validate
        st = self.s.structure
        with_labels = [t for t in sorted(st.types) if 'labels' in st.allowed_fields(t)]
        self.assertGreaterEqual(len(with_labels), 15, with_labels)
        for t in with_labels:
            got = validate({'labels': 'agentic-system'}, st, t)
            self.assertEqual(got['labels'], ['agentic-system'], t)
        with_links = [(t, k) for t in sorted(st.types)
                      for k in sorted(p['key'] for p in st.types[t].props if p.get('kind') == 'links')]
        self.assertEqual(with_links, [('initiative', 'depends_on'), ('spec', 'stories'), ('story', 'depends_on')])
        for t, k in with_links:
            self.assertEqual(validate({k: 'STY-1'}, st, t)[k], ['STY-1'], (t, k))

    def test_the_fields_that_declare_a_list_are_read_from_the_structure(self):
        """`list_fields` derives them, so a type that declares one more `kind='links'` prop is covered the day it
        declares it — the reason this is not a list written out in the Store."""
        from tm.store import list_fields
        self.assertEqual(list_fields(self.s.structure, 'initiative'), {'depends_on'})
        self.assertEqual(list_fields(self.s.structure, 'spec'), {'stories'})
        self.assertEqual(list_fields(self.s.structure, 'task'), set())

    def test_a_list_and_nothing_are_untouched(self):
        """Only a string is wrapped: `None` is not `[]` for every field (`reminders` None means the vault's default),
        so nothing else may be coerced here."""
        from tm.store import as_list
        for v in (None, [], ['a', 'b'], {'x': 1}, 0, False):
            self.assertIs(as_list(v, 'k'), v, repr(v))
        self.assertEqual(as_list('  one  ', 'k'), ['one'])
        self.assertEqual(as_list('   ', 'k'), [])

    def test_the_codec_alone_does_not_make_characters_either(self):
        """The validator is the gate; this is the writer behind it, called the way a structure's codec can be."""
        from tm.structures.ticketing.codec import TicketingCodec
        c, r = TicketingCodec(), self.s._resolver()
        self.assertEqual(c.encode('task', {'labels': 'agentic-system'}, {}, r)['tags'], ['agentic-system'])
        for empty in ('', None, []):
            self.assertEqual(c.encode('task', {'labels': empty}, {}, r)['tags'], [], repr(empty))
        out = c.encode('initiative', {'depends_on': 'ECD-INI-001'}, {}, r)
        self.assertEqual(len(out['depends_on']), 1, out['depends_on'])


class StatusLogTimeTest(TicketingBase):
    """SUP-2056: a `status_log` entry carries the time it happened, not only the day.

    `stamp[:10]` gave the measurement day resolution: an initiative opened and closed on one day measured 0 h, one
    of two days measured 48 h flat. The shape is additive — `date` keeps meaning a day and a new `at` carries the
    minute — so the entries already written stay byte for byte, and
    `completed_at`, which five modules of the page read as a date, does not change type.
    """

    def log_of(self, item):
        return fm.parse(fm.split(read(self.root, self.s.read(item['key'])['path']))[0])['status_log']

    def move(self, item, status, at, by='owner'):
        """A status change at a moment of my choosing: the Store stamps a write from `now_stamp()`."""
        with unittest.mock.patch('tm.store.now_stamp', return_value=at):
            self.s.update(item['key'], {'status': status}, by=by)

    def test_a_new_entry_carries_the_minute_and_the_day(self):
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        self.move(task, 'ToDo', '2026-03-04T09:10')
        entry = self.log_of(task)[-1]
        self.assertEqual(entry, {'date': '2026-03-04', 'at': '2026-03-04T09:10',
                                 'from': '1. Backlog', 'to': '2. ToDo', 'by': 'owner'})

    def test_two_moves_on_one_day_are_told_apart(self):
        """What the ticket is for: the span between two moves, which day resolution reported as zero."""
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        self.move(task, 'ToDo', '2026-03-04T09:10')
        self.move(task, 'Done', '2026-03-04T16:45')
        log = self.log_of(task)[-2:]
        self.assertEqual([e['at'] for e in log], ['2026-03-04T09:10', '2026-03-04T16:45'])
        self.assertEqual([e['date'] for e in log], ['2026-03-04', '2026-03-04'])
        from tm.structures.ticketing import codec as tcodec
        moments = [tcodec.entry_moment(e) for e in log]
        self.assertEqual(moments, ['2026-03-04T09:10', '2026-03-04T16:45'])
        self.assertNotEqual(moments[0], moments[1], 'the span the ticket wanted to measure')

    def test_an_entry_from_before_is_read_at_the_resolution_it_has(self):
        """The tolerant half: a date-only entry answers with a day, and says so by having no `at`."""
        from tm.structures.ticketing import codec as tcodec
        old = {'date': '2026-01-02', 'from': '', 'to': '2. ToDo', 'by': 'migration'}
        new = {'date': '2026-01-02', 'at': '2026-01-02T11:30', 'from': '', 'to': '4. Done', 'by': 'owner'}
        self.assertEqual((tcodec.entry_moment(old), tcodec.entry_day(old)), ('2026-01-02', '2026-01-02'))
        self.assertEqual((tcodec.entry_moment(new), tcodec.entry_day(new)), ('2026-01-02T11:30', '2026-01-02'))
        # An entry a later tool writes with `at` alone still gives a day.
        self.assertEqual(tcodec.entry_day({'at': '2026-01-02T11:30'}), '2026-01-02')
        self.assertIsNone(tcodec.entry_moment({}))
        self.assertIsNone(tcodec.entry_moment('not a dict'))

    def test_an_entry_written_before_is_appended_to_and_gains_no_invented_time(self):
        """The entries already on disk keep every key and value they had, and no `at`
        is put on them: the time those moves happened was never recorded, so a migration could only invent it.

        The `status_log` line itself is re-emitted when the app appends to it, as it always has been (`encode`
        replaces the whole key); what this pins is that the old entry's CONTENT is untouched and that appending
        reaches no other key."""
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        path = os.path.join(self.root, self.s.read(task['key'])['path'])
        with open(path, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('status_log: []\n', text)
        historic = 'status_log:\n- {date: 2026-01-02, from: "", to: "2. ToDo", by: migration}\n'
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text.replace('status_log: []\n', historic, 1))
        with open(path, encoding='utf-8') as f:
            before = f.read()
        self.move(task, 'Done', '2026-03-04T16:45')
        log = self.log_of(task)
        self.assertEqual(len(log), 2)
        self.assertEqual(log[0], {'date': '2026-01-02', 'from': '', 'to': '2. ToDo', 'by': 'migration'})
        self.assertNotIn('at', log[0], 'no time is invented for a move that never recorded one')
        self.assertEqual(log[1]['at'], '2026-03-04T16:45')
        after = read(self.root, self.s.read(task['key'])['path'])
        self.assertEqual(self.changed_keys(before, after),
                         {'status_ticket', 'status_log', 'updated_date', '- {date'})

    def test_completed_at_is_still_a_day(self):
        """A date, deliberately: `at` on the entry is the new precision, and `completed_at` is read as a date by
        the page (timeline.js, suggestions.js, planrows.js) and compared for equality in panel.js."""
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        self.move(task, 'Done', '2026-03-04T16:45')
        self.assertEqual(self.s.read(task['key'])['fields']['completed_at'], '2026-03-04')

    def test_completed_at_of_a_log_that_has_only_days(self):
        """Tolerance where it is read, not only where it is written: `_closed_at` goes through `entry_day`."""
        from tm.structures.ticketing.codec import TicketingCodec
        c = TicketingCodec()
        log = [{'date': '2026-01-02', 'from': '', 'to': '2. ToDo', 'by': 'migration'},
               {'date': '2026-01-09', 'from': '2. ToDo', 'to': '4. Done', 'by': 'migration'}]
        self.assertEqual(c._closed_at('task', log, 'Done'), '2026-01-09')
        self.assertEqual(c._closed_at('task', [{'at': '2026-01-09T08:00', 'to': '4. Done'}], 'Done'), '2026-01-09')
        self.assertIsNone(c._closed_at('task', log, 'ToDo'))


class ProjectDiscardReasonTest(TicketingBase):
    """SUP-408: discarding a project says why; a task is deliberately left with no field and no gate.

    `project` and `task` have statuses but are not in `TRANSITIONS`, so `_check_transition` — where the reason gate
    lives for every other type — never runs for either, and `discard_reason` was declared only by `initiative`,
    `story` and `support`. The owner settled the shape in the ticket: "Solo a Project, para task no hace falta".
    """

    def test_a_project_declares_the_field(self):
        self.assertIn('discard_reason', self.s.structure.allowed_fields('project'))
        prop = next(p for p in self.s.structure.types['project'].props if p['key'] == 'discard_reason')
        # In Settings under *Paused or discarded*, the group the other types' sits under in Delivery — a project
        # shows none of its own fields in Properties. And `later`, so the create form does not ask for it.
        self.assertEqual((prop['label'], prop['kind'], prop['tab'], prop['group'], prop.get('later')),
                         ('Discard reason', 'text', 'settings', 'Paused or discarded', True))

    def test_an_agent_cannot_discard_a_project_without_one(self):
        with self.assertRaises(StoreError) as caught:
            self.s.update(self.hb['key'], {'status': 'Discarded'})
        self.assertEqual(caught.exception.status, 400)
        self.assertIn('discard reason', str(caught.exception))
        self.assertNotEqual(self.s.read(self.hb['key'])['fields']['status'], 'Discarded', 'nothing was written')

    def test_an_agent_can_discard_it_with_one(self):
        self.s.update(self.hb['key'], {'status': 'Discarded', 'discard_reason': 'merged into Acme Web'})
        f = self.s.read(self.hb['key'])['fields']
        self.assertEqual((f['status'], f['discard_reason']), ('Discarded', 'merged into Acme Web'))

    def test_a_reason_already_on_the_project_is_enough(self):
        """The gate reads the fields as they will be, so a reason written in an earlier change counts."""
        self.s.update(self.hb['key'], {'discard_reason': 'merged into Acme Web'})
        self.s.update(self.hb['key'], {'status': 'Discarded'})
        self.assertEqual(self.s.read(self.hb['key'])['fields']['status'], 'Discarded')

    def test_blank_is_not_a_reason(self):
        for blank in ('', '   ', None):
            with self.assertRaises(StoreError, msg=repr(blank)):
                self.s.update(self.hb['key'], {'status': 'Discarded', 'discard_reason': blank})

    def test_the_owner_moves_it_freely(self):
        """Gates bind an agent's change, never the owner's: `1 → 2. ToDo` and `→ 7. Discarded` are the owner's."""
        self.s.update(self.hb['key'], {'status': 'Discarded'}, by='owner')
        self.assertEqual(self.s.read(self.hb['key'])['fields']['status'], 'Discarded')

    def test_the_gate_is_only_about_reaching_discarded(self):
        """Every other move of a project is untouched: it is not in TRANSITIONS and this adds no edge."""
        for status in ('ToDo', 'InProgress', 'OnHold', 'Done', 'Backlog'):
            self.s.update(self.hb['key'], {'status': status})
            self.assertEqual(self.s.read(self.hb['key'])['fields']['status'], status)
        self.assertNotIn('project', rules.TRANSITIONS)
        # And a project already discarded is not asked again for a change that is not a move.
        self.s.update(self.hb['key'], {'status': 'Discarded', 'discard_reason': 'merged'})
        self.s.update(self.hb['key'], {'repo': '~/github/x'})
        self.assertEqual(self.s.read(self.hb['key'])['fields']['status'], 'Discarded')

    def test_a_task_is_left_exactly_as_it_was(self):
        """Deliberate, not an oversight: the most numerous type of the vault gets no field and no gate. The cost is
        that SPEC-329's "discarded, with a reason written" cannot be met for a task with a field — that spec lives in
        the owner's other vault, and it is the owner's to settle, not this repo's."""
        self.assertNotIn('discard_reason', self.s.structure.allowed_fields('task'))
        self.assertNotIn('task', rules.TRANSITIONS)
        task = self.s.create('task', 'Revisar', {'project': 'HB'})
        self.s.update(task['key'], {'status': 'Discarded'})
        self.assertEqual(self.s.read(task['key'])['fields']['status'], 'Discarded')

    def test_the_other_types_still_gate_through_the_graph(self):
        """The types that were already gated are untouched: their reason is still asked by `_check_transition`."""
        ini = self.s.create('initiative', 'Checkout', {'initiative_kind': 'product', 'project': 'ECD'})
        with self.assertRaises(StoreError) as caught:
            self.s.update(ini['key'], {'status': 'Discarded'})
        self.assertIn('discard reason', str(caught.exception))
