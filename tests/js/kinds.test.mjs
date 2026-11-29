import assert from 'node:assert/strict';
import { after, describe, it } from 'node:test';
import { hasDeliveringInitiative, hides, initiativeHas, initiativeKindOf, kindById, kindFor, projectOf, propsOf,
  setStructure, shownWhen, widensTo } from '../../static/js/rules.js';
import { FOLDER_PER_TYPE } from '../../static/js/structure.js';

// The folder-per-type structure dressed as Ticketing's: project-scoped types and the three initiative kinds as
// tm/structures/kinds.py publishes them (GET /api/structure `kinds` and the extras the page reads with them).
const KINDS = [
  { id: 'product', label: 'Product', delivers: true, widens: ['system'], hidden: {} },
  { id: 'system', label: 'Agentic system', delivers: true, widens: ['product'], hidden: {} },
  { id: 'simple', label: 'Simple', delivers: false, widens: ['product', 'system'], hidden: { initiative: ['size', 'prd'] } },
];
const WITH_KINDS = {
  ...FOLDER_PER_TYPE, kinds: KINDS, kind_key: 'initiative_kind', new_kind: 'simple',
  project_scoped: ['initiative', 'story', 'support', 'hotfix', 'prd', 'plan', 'analysis'],
  initiative_delivery_types: ['story', 'prd', 'plan'],
  types: [...FOLDER_PER_TYPE.types.filter((t) => t.name !== 'project'),
    { name: 'project',
      parents: [],
      closed: [],
      props: [{ key: 'execution_mode' }, { key: 'repo' }, { key: 'managed_by', needs: 'repo' }, { key: 'goal' }] }],
};
// `stale`: the `project_kind` a project said before kinds moved to initiatives. No type declares it any more
// (STY-5371), so a note restored from a backup may carry it and nothing reads it.
const project = (key, stale) => ({ type: 'project', fields: { project_key: key, ...(stale ? { project_kind: stale } : {}) } });
const ini = (project, kind, extra = {}) => ({ type: 'initiative', fields: { project, ...(kind ? { initiative_kind: kind } : {}), ...extra } });

describe('initiative kinds', () => {
  after(() => setStructure(FOLDER_PER_TYPE));

  it('a structure without kinds has none', () => {
    setStructure({ ...FOLDER_PER_TYPE, project_scoped: ['story', 'hotfix'] });
    assert.equal(kindById('product'), null);
    assert.equal(initiativeKindOf({ initiative_kind: 'product' }), null);
    assert.equal(kindFor(ini('AC', 'simple')), null);
  });

  it('an initiative reads its own kind, else the one a new one is born as; never its project’s', () => {
    setStructure(WITH_KINDS);
    assert.equal(kindById('simple').id, 'simple');
    assert.equal(kindById('nonsense'), null);
    assert.equal(initiativeKindOf({ initiative_kind: 'system' }).id, 'system');
    assert.equal(initiativeKindOf({}).id, 'simple'); // `new_kind`: one meaning for the absence
    assert.equal(initiativeKindOf({ initiative_kind: 'nonsense' }).id, 'simple');
    // Its project's note still carries the stale `project_kind`: read by nobody (STY-5368, STY-5371).
    const old = project('OLD', 'product');
    assert.equal(kindFor(ini('OLD')).id, 'simple');
    assert.equal(kindFor(ini('OLD', 'system')).id, 'system');
    assert.equal(projectOf(ini('OLD'), [old]), old); // still the way to its project note, for everything else
    assert.equal(kindFor({ type: 'task', fields: {} }), null);
    assert.equal(kindFor({ type: 'story', fields: { project: 'OLD' } }), null); // only an initiative's fields hide
  });

  it('a kind only widens', () => {
    setStructure(WITH_KINDS);
    assert.deepEqual(widensTo('simple'), ['simple', 'product', 'system']);
    assert.deepEqual(widensTo('product'), ['product', 'system']);
    assert.deepEqual(widensTo(undefined), []);
  });

  it('a project holds a delivering initiative while one of them delivers, of any status', () => {
    setStructure(WITH_KINDS);
    const acme = project('ACME');
    assert.equal(hasDeliveringInitiative(acme.fields, [acme]), false);
    assert.equal(hasDeliveringInitiative(acme.fields, [acme, ini('ACME', 'simple')]), false);
    assert.equal(hasDeliveringInitiative(acme.fields, [acme, ini('ACME', 'simple'), ini('ACME', 'system', { status: 'Discarded' })]), true);
    assert.equal(hasDeliveringInitiative(acme.fields, [ini('OPS', 'product')]), false); // another project's
    // Its note's own kind from before no longer answers for it, and an initiative that says none is simple.
    assert.equal(hasDeliveringInitiative(project('OLD', 'product').fields, []), false);
    assert.equal(hasDeliveringInitiative(project('OLD', 'product').fields, [ini('OLD')]), false);
  });

  it('a story, a PRD and a plan hang only from a delivering initiative', () => {
    setStructure(WITH_KINDS);
    for (const t of ['story', 'prd', 'plan']) {
      assert.equal(initiativeHas(t, ini('MV'), []), false, t); // it says no kind: simple
      assert.equal(initiativeHas(t, ini('MV', 'product'), []), true, t);
    }
    assert.equal(initiativeHas('task', ini('MV'), []), true);
    // Every other type hangs from anything: a support ticket and a hotfix no longer ask their project's initiatives.
    for (const t of ['support', 'hotfix', 'analysis']) assert.equal(initiativeHas(t, project('MV'), [project('MV')]), true, t);
    const lab = project('LAB'); // on a project's page a story goes under one of its initiatives: while one delivers
    assert.equal(initiativeHas('story', lab, [lab, ini('LAB', 'simple')]), false);
    assert.equal(initiativeHas('story', lab, [lab, ini('LAB', 'simple'), ini('LAB', 'system')]), true);
    assert.equal(initiativeHas('task', lab, [lab]), true);
    assert.equal(initiativeHas('plan', { type: 'story', fields: {} }, []), true); // a plan of a story
  });

  it('hides what a kind leaves out; a project keeps its settings, whatever its initiatives are', () => {
    setStructure(WITH_KINDS);
    assert.equal(hides(kindById('simple'), 'initiative', 'size'), true);
    assert.equal(hides(kindById('product'), 'initiative', 'size'), false);
    assert.equal(hides(null, 'initiative', 'size'), false);
    const acme = project('ACME');
    const keys = (p) => propsOf('project', kindFor(p)).map((x) => x.key);
    // A project is never hidden by a kind (STY-5368): the same rows whatever its initiatives are, and the same
    // rows for a note that still carries the stale `project_kind`, which is no longer a field of any type (STY-5371).
    assert.deepEqual(keys(acme), ['execution_mode', 'repo', 'managed_by', 'goal']);
    assert.deepEqual(keys(project('OLD', 'product')), ['execution_mode', 'repo', 'managed_by', 'goal']);
  });

  it('a field that needs another is there only once that one has a value', () => {
    setStructure(WITH_KINDS);
    const managed = { key: 'managed_by', needs: 'repo' };
    assert.equal(shownWhen(managed, (k) => ({ repo: '~/github/x' })[k]), true);
    assert.equal(shownWhen(managed, (k) => ({ repo: '  ' })[k]), false);
    assert.equal(shownWhen(managed, () => undefined), false);
    assert.equal(shownWhen(managed, null), true); // nothing to read (a list's columns): every field
    const got = (fields) => propsOf('project', null, (k) => fields[k]).map((x) => x.key);
    assert.deepEqual(got({ repo: '~/github/x' }), ['execution_mode', 'repo', 'managed_by', 'goal']);
    assert.deepEqual(got({}), ['execution_mode', 'repo', 'goal']);
  });
});
