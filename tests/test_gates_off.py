"""STY-5353: a vault turns gates of the engine off in its `.task-manager/transitions.json` (`gates_off`).

Each gate (rules.GATES) has a case here: an agent's change that only that gate refuses. Each case runs three times,
each on a fresh vault — with no file it is refused; with that gate alone off it passes; with every other gate off it is
still refused. The third run is what proves that the id turns off that check and not a neighbour's. A gate added to
GATE_ROWS without a case fails `test_every_gate_has_a_case`.
"""
import json
import os
import tempfile
import unittest
from datetime import date

from tm import agentsmd
from tm.store import Store, StoreError
from tm.structures.ticketing import rules
from tests.test_ticketing import ROOT_FOLDERS

READY_BODY = '## Acceptance criteria\n\n#### Scenario: Pay\n- **WHEN** the cart goes to checkout\n- **THEN** it is one page\n'
FRESH = {'premise': 'verified', 'premise_verified': f'{date.today().isoformat()} @ abc123'}
OWNER = {'by': 'owner'}


def _initiative(s, kind='product', **values):
    return s.create('initiative', 'New checkout', {'project': 'ACME', 'initiative_kind': kind, **values})


def _story(s, ini, **values):
    return s.create('story', 'Pay', {'project': 'ACME', 'related_to': ini['key'], **values})


# Each case: a function of a fresh Store that sets the scene (as the owner, who meets no gate) and returns the agent's
# change that only its gate refuses.
def on_hold_reason(s):
    sup = s.create('support', 'Slow page', {'project': 'ACME'})
    return lambda: s.update(sup['key'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'resume_when': 'the CDN answers'}})


def on_hold_resume(s):
    sup = s.create('support', 'Slow page', {'project': 'ACME'})
    return lambda: s.update(sup['key'], {'status': 'OnHold', 'on_hold': {'by': 'me', 'why': 'waiting on the CDN'}})


def discard_reason(s):
    sup = s.create('support', 'Slow page', {'project': 'ACME'})
    return lambda: s.update(sup['key'], {'status': 'Discarded'})


def hotfix_rollback(s):
    sup = s.create('support', 'Down', {'project': 'ACME'})
    hfx = s.create('hotfix', 'Patch', {'project': 'ACME', 'related_to': sup['key']})
    s.update(hfx['key'], {'status': 'ToDo'}, **OWNER)
    return lambda: s.update(hfx['key'], {'status': 'InProgress'})


def hotfix_postmortem(s):
    sup = s.create('support', 'Down', {'project': 'ACME'})
    hfx = s.create('hotfix', 'Patch', {'project': 'ACME', 'related_to': sup['key'], 'rollback_plan': 'revert'})
    s.update(hfx['key'], {'status': 'Review'}, **OWNER)
    return lambda: s.update(hfx['key'], {'status': 'Done'})


def initiative_ready(s):
    ini = _initiative(s, size='S', regime='standard', **FRESH)  # all but its objective
    _story(s, ini)
    return lambda: s.update(ini['key'], {'status': 'ToDo'})


def initiative_premise(s):
    ini = _initiative(s, objective='paying is one page', size='S', regime='standard')  # all but its premise
    _story(s, ini)
    return lambda: s.update(ini['key'], {'status': 'ToDo'})


def initiative_delivers(s):
    ini = _initiative(s)
    s.update(ini['key'], {'status': 'InProgress'}, **OWNER)  # in work, with no story at all
    return lambda: s.update(ini['key'], {'status': 'Review'})


def initiative_children(s):
    ini = _initiative(s)
    _story(s, ini)  # one, still open
    s.update(ini['key'], {'status': 'InProgress'}, **OWNER)
    return lambda: s.update(ini['key'], {'status': 'Review'})


def story_ready(s):
    ini = _initiative(s)
    s.update(ini['key'], {'status': 'ToDo'}, **OWNER)
    story = _story(s, ini)  # the template's scenario, no spec impact
    return lambda: s.update(story['key'], {'status': 'ToDo'})


def serial(s):
    s.update(s.project_key, {'execution_mode': 'serial'}, **OWNER)
    _initiative(s)  # a project runs serial only while something of it delivers
    a = s.create('support', 'A', {'project': 'ACME'})
    b = s.create('support', 'B', {'project': 'ACME'})
    s.update(a['key'], {'status': 'InProgress'}, **OWNER)
    return lambda: s.update(b['key'], {'status': 'InProgress'})


def spec_active(s):
    spec = s.create('spec', 'Checkout', {'project': 'ACME'})  # the template's placeholders: no valid requirement
    return lambda: s.update(spec['key'], {'status': 'active'})


def initiative_widen_ready(s):
    ini = _initiative(s, kind='simple', objective='paying is one page')
    s.update(ini['key'], {'status': 'InProgress'}, **OWNER)  # in work, its premise never verified
    return lambda: s.update(ini['key'], {'initiative_kind': 'system'})


def initiative_widen_tasks(s):
    ini = _initiative(s, kind='simple', objective='paying is one page', size='S', regime='standard', **FRESH)
    s.create('task', 'Draw the page', {'project': 'ACME', 'related_to': ini['key']})  # open
    s.update(ini['key'], {'status': 'InProgress'}, **OWNER)
    return lambda: s.update(ini['key'], {'initiative_kind': 'system'})


CASES = {f.__name__: f for f in (on_hold_reason, on_hold_resume, discard_reason, hotfix_rollback, hotfix_postmortem,
                                 initiative_ready, initiative_premise, initiative_delivers, initiative_children,
                                 story_ready, serial, spec_active, initiative_widen_ready, initiative_widen_tasks)}


class GatesOffBase(unittest.TestCase):
    def vault(self, cfg=None):
        """A fresh Projects vault with one project, ACME, and `cfg` as its transitions.json (none when None)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for d in ROOT_FOLDERS:  # what a Projects vault has at its root, so its Store writes
            os.makedirs(os.path.join(tmp.name, d))
        if cfg is not None:
            os.makedirs(os.path.join(tmp.name, '.task-manager'))
            with open(os.path.join(tmp.name, '.task-manager', 'transitions.json'), 'w', encoding='utf-8') as f:
                f.write(cfg if isinstance(cfg, str) else json.dumps(cfg))
        s = Store(tmp.name, structure='ticketing', enforce_structure=True)
        s.project_key = s.create('project', 'Acme Web', {'project_key': 'ACME'})['key']
        return s


class GatesOffTest(GatesOffBase):
    def test_every_gate_has_a_case(self):
        self.assertEqual(set(CASES), set(rules.GATES))

    def test_all_on_by_default(self):
        for gate, case in CASES.items():
            with self.subTest(gate):
                with self.assertRaises(StoreError):
                    case(self.vault())()

    def test_one_gate_off_lets_its_change_through_and_only_its_own(self):
        for gate, case in CASES.items():
            with self.subTest(gate):
                case(self.vault({'gates_off': [gate]}))()  # passes: that gate is off there
                others = [g for g in rules.GATES if g != gate]
                with self.assertRaises(StoreError):  # every other gate off, and this one still binds
                    case(self.vault({'gates_off': others}))()

    def test_an_unknown_gate_sets_the_file_aside_and_every_gate_stays_on(self):
        s = self.vault({'gates_off': ['initiative_premise', 'premise'],
                        'transitions': {'support': {'ToDo': ['InProgress', 'Backlog', 'Discarded', 'Review']}}})
        err = s.status_config()['transitions_error']
        self.assertIn('premise is not a gate', err)
        self.assertIn('every gate', err)
        self.assertEqual(s.vault_gates_off(), frozenset())
        self.assertIs(s.vault_transitions(), rules.TRANSITIONS)  # nothing of it applies, its valid moves neither
        with self.assertRaises(StoreError):
            initiative_premise(s)()
        for bad, says in (({'gates_off': 'serial'}, 'must be a list of gates'), ({'gates_off': [3]}, 'must be a list of gates')):
            with self.subTest(bad):
                self.assertIn(says, self.vault(bad).status_config()['transitions_error'])

    def test_the_owner_meets_no_gate_either_way(self):
        s = self.vault({'gates_off': ['serial']})
        sup = s.create('support', 'Slow page', {'project': 'ACME'})
        self.assertEqual(s.update(sup['key'], {'status': 'Discarded'}, **OWNER)['fields']['status'], 'Discarded')

    def test_the_discard_reason_gate_is_only_of_the_types_that_keep_the_field(self):
        """SUP-5317: a prd or a goal has no `discard_reason`, so asking an agent for one was a refusal it could never
        meet. Every gate on, and they are discarded with none; a support ticket, in the same vault, is still asked."""
        s = self.vault()
        prd = s.create('prd', 'Vision', {'project': 'ACME'})
        goal = s.create('goal', 'Ship faster', {})
        for key in (prd['key'], goal['key']):
            self.assertEqual(s.update(key, {'status': 'Discarded'})['fields']['status'], 'Discarded')
        with self.assertRaises(StoreError):
            discard_reason(s)()
        row = next(ts for g, ts, *_ in rules.GATE_ROWS if g == 'discard_reason')
        self.assertEqual(set(row), rules.DISCARD_REASON_TYPES)
        self.assertNotIn('prd', row)
        self.assertNotIn('goal', row)

    def test_a_project_s_discard_reason_is_the_same_gate(self):
        for cfg, refused in ((None, True), ({'gates_off': ['discard_reason']}, False)):
            with self.subTest(cfg=cfg):
                s = self.vault(cfg)
                if refused:
                    with self.assertRaises(StoreError):
                        s.update(s.project_key, {'status_project': 'Discarded', 'status': 'Discarded'})
                else:
                    s.update(s.project_key, {'status': 'Discarded'})


class GuideConditionsTest(GatesOffBase):
    def section(self, text, title):
        return text.split(f'\n{title}\n', 1)[1].split('\n## ', 1)[0]

    def test_the_conditions_list_only_the_gates_that_are_on(self):
        rows = {g: needs for g, _, _, needs in rules.GATE_ROWS if g}
        off = ['initiative_premise', 'serial', 'on_hold_resume']
        conds = self.section(agentsmd.render(self.vault({'gates_off': off}).agents_info()), '### Conditions')
        for gate, needs in rows.items():
            (self.assertNotIn if gate in off else self.assertIn)(agentsmd._cell(needs), conds, gate)
        self.assertIn('a kind only widens', conds)  # a rule of the format, not a gate: always said
        # And it says the invariant, not one of its three edges: enumerating `simple → …` read as the whole
        # list, so an agent took `system → product` for refused while `widens` accepts it (SUP-5378).
        self.assertIn('never back to simple', conds)
        every = self.section(agentsmd.render(self.vault().agents_info()), '### Conditions')
        for needs in rows.values():
            self.assertIn(agentsmd._cell(needs), every)


if __name__ == '__main__':
    unittest.main()
